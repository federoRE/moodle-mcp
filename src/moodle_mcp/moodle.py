import ipaddress
from enum import Enum
from urllib.parse import urljoin, urlsplit

import requests
from glom import delete

from .logger import logger
from .security import read_secret, redact
from .utils import getenv

MOODLE_URL = getenv("MOODLE_URL")
# From MOODLE_TOKEN or, for Docker secrets, from the file named by MOODLE_TOKEN_FILE.
# A bad MOODLE_TOKEN_FILE must not crash the import: main() reports it instead.
try:
    MOODLE_TOKEN = read_secret("MOODLE_TOKEN")
    TOKEN_ERROR = None
except ValueError as exc:
    MOODLE_TOKEN, TOKEN_ERROR = None, str(exc)

MAX_REDIRECTS = 5
_REDIRECT_CODES = {301, 302, 303, 307, 308}


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.scheme.lower(), parts.netloc.lower()


def _is_loopback_host(hostname: str) -> bool:
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def check_configuration() -> list[str]:
    """Problems with MOODLE_URL / MOODLE_TOKEN, as human-readable messages."""
    problems = []
    if TOKEN_ERROR:
        problems.append(TOKEN_ERROR)
    elif not MOODLE_TOKEN:
        problems.append("MOODLE_TOKEN (or MOODLE_TOKEN_FILE) is not set")
    if not MOODLE_URL:
        problems.append("MOODLE_URL is not set")
        return problems
    parts = urlsplit(MOODLE_URL)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        problems.append("MOODLE_URL must be an absolute http(s) URL")
    elif parts.scheme == "http" and not _is_loopback_host(parts.hostname):
        problems.append("MOODLE_URL must use https: the token is sent in the URL")
    if parts.query or parts.fragment or parts.username or parts.password:
        problems.append("MOODLE_URL must not contain a query string, fragment or credentials")
    return problems


def moodle_get(url: str, *, base_url: str | None = None, params: dict | None = None,
               stream: bool = False, timeout=30) -> requests.Response:
    """GET that only ever talks to the Moodle site, redirects included.

    Redirects are followed by hand, up to MAX_REDIRECTS, and only while they stay
    on the same scheme and host as ``base_url`` (default MOODLE_URL). A redirect
    anywhere else is refused before any request is made, so a token in the
    query string can never be forwarded to another host.
    """
    origin = _origin(base_url or MOODLE_URL or "")
    for _ in range(MAX_REDIRECTS + 1):
        if _origin(url) != origin:
            raise RuntimeError("Refused a redirect away from the Moodle site")
        response = requests.get(url, params=params, stream=stream, timeout=timeout,
                                allow_redirects=False)
        if response.status_code not in _REDIRECT_CODES:
            return response
        location = response.headers.get("Location")
        response.close()
        if not location:
            raise RuntimeError(f"Moodle answered HTTP {response.status_code} without a redirect target")
        url, params = urljoin(url, location), None
    raise RuntimeError("Too many redirects from Moodle")


class MoodleAPIError(Exception):
    """Raised when the Moodle API returns an error response."""

    def __init__(self, error_code: str, message: str, function: str):
        self.error_code = error_code
        self.message = message
        self.function = function
        super().__init__(f"Moodle API error [{error_code}] in {function}: {message}")


class APIFunction(Enum):
    core_calendar_get_calendar_upcoming_view = (
        "core_calendar_get_calendar_upcoming_view"
    )
    core_webservice_get_site_info = "core_webservice_get_site_info"
    core_enrol_get_users_courses = "core_enrol_get_users_courses"
    core_course_search_courses = "core_course_search_courses"
    core_enrol_get_course_enrolment_methods = "core_enrol_get_course_enrolment_methods"
    enrol_self_get_instance_info = "enrol_self_get_instance_info"
    enrol_self_enrol_user = "enrol_self_enrol_user"
    core_course_get_contents = "core_course_get_contents"
    mod_assign_get_assignments = "mod_assign_get_assignments"
    mod_assign_get_submission_status = "mod_assign_get_submission_status"
    gradereport_overview_get_course_grades = (
        "gradereport_overview_get_course_grades"
    )
    gradereport_user_get_grade_items = "gradereport_user_get_grade_items"
    core_course_get_updates_since = "core_course_get_updates_since"
    mod_forum_get_forums_by_courses = "mod_forum_get_forums_by_courses"
    mod_forum_get_forum_discussions = "mod_forum_get_forum_discussions"
    core_completion_get_course_completion_status = (
        "core_completion_get_course_completion_status"
    )
    core_calendar_get_calendar_events = "core_calendar_get_calendar_events"


# Fields not needed for specific API functions
# Using `glom` to extract fields not needed
DELETE_FIELDS = {
    APIFunction.core_calendar_get_calendar_upcoming_view: [
        "events.*.course.courseimage"
    ],
    APIFunction.core_course_get_contents: [
        "*.modules.*.modicon",
        "*.modules.*.modplural",
        "*.modules.*.onclick",
        "*.modules.*.afterlink",
        "*.modules.*.customdata",
        "*.modules.*.contents.*.filepath",
        "*.modules.*.contents.*.timecreated",
        "*.modules.*.contents.*.timemodified",
        "*.modules.*.contents.*.sortorder",
        "*.modules.*.contents.*.isexternalfile",
        "*.modules.*.contents.*.repositorytype",
        "*.modules.*.contents.*.userid",
        "*.modules.*.contents.*.author",
        "*.modules.*.contents.*.license",
        "*.modules.*.contents.*.mimetype",
        "*.modules.*.completiondata",
        "*.modules.*.contentsinfo",
    ],
    APIFunction.mod_assign_get_submission_status: [
        "lastattempt.submission.plugins",
        "feedback.plugins",
        "feedback.grade.grader",
    ],
    APIFunction.mod_forum_get_forum_discussions: [
        "discussions.*.messageinlinefiles",
        "discussions.*.attachments",
    ],
}


def format_moodle_array_params(key: str, values: list) -> dict:
    """Format a list of values as Moodle-style array parameters.

    e.g. format_moodle_array_params('courseids', [5, 10])
         -> {'courseids[0]': 5, 'courseids[1]': 10}
    """
    return {f"{key}[{i}]": v for i, v in enumerate(values)}


def get_moodle_api_data(
    function: APIFunction, params: dict = None, use_original_data=True
):
    request_params = {
        "wstoken": MOODLE_TOKEN,
        "wsfunction": function.value,
        "moodlewsrestformat": "json",
    }
    if params:
        request_params.update(params)

    logger.info(
        f"Getting moodle data for `{function.value}`"
        f" with params: {list(params.keys()) if params else 'none'}"
    )

    try:
        if function == APIFunction.enrol_self_enrol_user:
            # Never replay a POST (with the token in the body) to a redirect target.
            rsp = requests.post(MOODLE_URL, data=request_params, timeout=30,
                                allow_redirects=False)
        else:
            rsp = moodle_get(MOODLE_URL, params=request_params, timeout=30)
    except requests.RequestException as e:
        # Requests exceptions can contain the URL, token and enrolment key.
        logger.error(f"Network error calling {function.value}: {type(e).__name__}")
        message = "Network request failed."
        if function == APIFunction.enrol_self_enrol_user:
            message += " Enrolment outcome is unknown; check get_my_courses before retrying."
        raise MoodleAPIError("network_error", message, function.value) from None

    if rsp.status_code != 200:
        logger.error(f"Moodle API HTTP error: {rsp.status_code} for {function.value}")
        raise MoodleAPIError(
            "http_error",
            redact(f"HTTP {rsp.status_code}: {rsp.text[:200]}"),
            function.value,
        )

    data = rsp.json()

    # Moodle returns errors as JSON with 'errorcode' and 'message' fields
    if isinstance(data, dict) and "errorcode" in data:
        error_msg = data.get("message", "Unknown Moodle API error")
        error_code = data.get("errorcode", "unknown")
        error_msg = redact(str(error_msg))
        logger.error(f"Moodle API error: [{error_code}] {error_msg}")
        raise MoodleAPIError(str(error_code), error_msg, function.value)

    if use_original_data:
        return data

    for field_path in DELETE_FIELDS.get(function, []):
        delete(data, field_path, ignore_missing=True)

    return data
