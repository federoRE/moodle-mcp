import functools
import sys

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent, ToolAnnotations
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from . import api
from . import cache
from . import moodle
from . import enrolment
from . import downloads
from . import reader
from . import transport
from .logger import logger
from .security import redact, redact_data

mcp = MCPServer("moodle-mcp", dependencies=["glom", "requests"])


# Failures we anticipate and describe ourselves; their messages reach the model.
EXPECTED_ERRORS = (ValueError, RuntimeError, FileExistsError, moodle.MoodleAPIError)
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)


def safe_tool(function):
    """Redact results and errors of a tool, and let expected errors through.

    Results: every string is scrubbed of token query parameters and of the token
    value itself. Errors: the SDK shows only "Error executing tool <name>" for
    any exception that is not a ToolError, which hides useful messages such as
    "File not found or ambiguous". EXPECTED_ERRORS are turned into ToolError with
    a redacted message; anything else stays generic (and is logged, redacted).
    """
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return redact_data(function(*args, **kwargs))
        except EXPECTED_ERRORS as exc:
            raise ToolError(redact(str(exc))) from exc
    return wrapper


def tool(**kwargs):
    """Register a tool on ``mcp`` behind ``safe_tool``."""
    def register(function):
        return mcp.tool(**kwargs)(safe_tool(function))
    return register


@tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def list_course_files(courseid: int) -> list[downloads.CourseFile]:
    """List downloadable course files with module IDs, names, paths and sizes, without tokens."""
    return downloads.list_course_files(courseid)


@tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def read_course_file(courseid: int, moduleid: int, filename: str | None = None,
                     filepath: str | None = None, pages: str | int | None = None,
                     offset: int = 0) -> list[TextContent]:
    """Read the text of a course file: PDF, PPTX, DOCX, plain text or source code.

    Use list_course_files to find moduleid and filename; pass filepath when a folder
    has duplicate names. pages selects PDF pages or PPTX slides ("3", "2-5",
    "1,4,7-9", "10-"); default is all. Returns at most 100,000 characters of text
    after a short header; when the header says the text continues, call again
    with the same pages and the offset it gives.
    Each PDF page or slide starts with a "--- Page N/total ---" header. Pages
    without text (scans, formulas, diagrams) are flagged: use view_course_page.
    """
    # Clients may send a single page as a number (pages=3) rather than "3".
    pages = str(pages) if isinstance(pages, int) else pages
    page = reader.read_course_file(courseid, moduleid, filename, filepath, pages, offset)
    # Two plain text blocks rather than structured output: structured results are
    # sent twice (as data and as JSON text), which would double the size and push
    # 100,000 characters past claude.ai's ~150,000-character tool result limit.
    return [TextContent(type="text", text=reader.describe_page(page)),
            TextContent(type="text", text=page["text"] or "(no text)")]


@tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def view_course_page(courseid: int, moduleid: int, filename: str | None = None,
                     filepath: str | None = None, page: int = 1) -> list[TextContent | Image]:
    """Show one page of a course PDF as an image (1-based page number).

    Use it for formulas, diagrams, tables and scanned pages that read_course_file
    cannot extract well. Use list_course_files to find moduleid and filename.
    """
    image, image_format, total, name = reader.view_course_page(
        courseid, moduleid, filename, filepath, page)
    return [TextContent(type="text", text=f"{name}: page {page} of {total}"),
            Image(data=image, format=image_format)]


@tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                    open_world_hint=True))
def download_course_files(courseid: int, output_dir: str | None = None) -> downloads.CourseDownloadResult:
    """Download all course files exposed by Moodle's course contents API in one call.

    Use an absolute output_dir; default is ~/Downloads/moodle-mcp/<courseid>/course
    (or $MOODLE_MCP_DOWNLOAD_DIR/<courseid>/course when that is set).
    Files are grouped by module ID and file identity to avoid duplicate names.
    Repeat with the same directory to skip unchanged files verified by SHA-256.
    New versions are saved separately; existing/local files are preserved.
    A local manifest tracks progress for resuming after failures. Each file's
    status is returned; one failed download does not stop the other files.
    Excludes external links, embedded page/forum attachments and video streams.
    Maximum size is 250 MiB per file; removed remote files are kept locally.
    """
    return downloads.download_course_files(courseid, output_dir)


@tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                    open_world_hint=True))
def download_course_file(courseid: int, moduleid: int, filename: str | None = None,
                         output_dir: str | None = None,
                         filepath: str | None = None) -> downloads.DownloadResult:
    """Download a Moodle course file to the local machine using token authentication.

    Use list_course_files to find moduleid and filename. Specify filepath when
    duplicate names exist in a folder resource. output_dir should be an absolute
    local directory; default is ~/Downloads/moodle-mcp/<courseid> (or
    $MOODLE_MCP_DOWNLOAD_DIR/<courseid> when that is set).
    Returns the local path, size and SHA-256. Existing files are never overwritten.
    Maximum download size is 250 MiB. External links are not downloaded.
    """
    return downloads.download_course_file(courseid, moduleid, filename, output_dir, filepath)


@tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def search_courses(query: str, page: int = 0, perpage: int = 20) -> enrolment.CourseSearch:
    """Search the visible Moodle course catalogue, including courses not enrolled in.

    Page is zero-based; perpage is 1-100. Returns total matches and enrolment types.
    """
    return enrolment.search_courses(query, page, perpage)


@tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def get_course_enrolment_methods(courseid: int) -> list[enrolment.EnrolmentMethod]:
    """List enrolment methods and instance IDs. Status is true if available, otherwise a reason."""
    return enrolment.get_course_enrolment_methods(courseid)


@tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def get_self_enrolment_info(instanceid: int) -> enrolment.SelfEnrolmentInfo:
    """Check a self-enrolment instance's availability and whether an enrolment key is required."""
    return enrolment.get_self_enrolment_info(instanceid)


@tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                    idempotent_hint=False, open_world_hint=True))
def self_enrol_course(courseid: int, password: str = "",
                      instanceid: int | None = None) -> enrolment.EnrolmentResult:
    """Enrol the authenticated user in a course using Moodle self enrolment.

    Use when the user requests joining that course. Check enrolment methods first;
    specify instanceid if multiple self-enrolment options exist. Password is the
    optional enrolment key. Only status=true means success; inspect warnings on
    failure. Moodle restrictions still apply. After a network error, check
    get_my_courses before retrying because enrolment may already have succeeded.
    """
    return enrolment.self_enrol_course(courseid, password, instanceid)


@tool(annotations=READ_ONLY)
def get_upcoming_events() -> list[api.UpcomingEvent]:
    """Get upcoming events from moodle"""
    return api.get_upcoming_events()


@tool(annotations=READ_ONLY)
def get_my_courses() -> list[api.Course]:
    """Get all courses the current user is enrolled in"""
    return api.get_my_courses()


@tool(annotations=READ_ONLY)
def get_course_content(courseid: int) -> list[api.CourseSection]:
    """Get sections and modules for a specific course by its ID"""
    return api.get_course_content(courseid)


@tool(annotations=READ_ONLY)
def get_assignments(courseids: list[int] | None = None) -> list[api.Assignment]:
    """Get assignments for courses. Optionally filter by course IDs. Returns all enrolled courses' assignments if no course IDs are provided."""
    return api.get_assignments(courseids)


@tool(annotations=READ_ONLY)
def get_assignment_status(assignid: int) -> api.AssignmentStatus:
    """Get submission and grading status for a specific assignment by its ID"""
    return api.get_assignment_status(assignid, with_dates=True)


@tool(annotations=READ_ONLY)
def get_upcoming_deadlines() -> list[api.UpcomingDeadline]:
    """Get upcoming assignment deadlines across all courses, sorted by due date"""
    return api.get_upcoming_deadlines()


@tool(annotations=READ_ONLY)
def get_grades(courseid: int | None = None) -> list[api.CourseGrade] | list[api.GradeItem]:
    """Get grade overview for all courses, or detailed grades for a specific course if courseid is provided"""
    return api.get_grades(courseid)


@tool(annotations=READ_ONLY)
def search_course_materials(query: str) -> list[api.SearchResult]:
    """Search across all course materials by query string"""
    return api.search_course_materials(query)


@tool(annotations=READ_ONLY)
def semester_dashboard() -> api.SemesterDashboard:
    """Get an aggregated overview combining courses, upcoming deadlines, and grades"""
    return api.semester_dashboard()


@tool(annotations=READ_ONLY)
def get_actionable_tasks() -> list[api.ActionableTask]:
    """Returns prioritized list of tasks needing action, sorted by urgency (overdue first)"""
    return api.get_actionable_tasks()


@tool(annotations=READ_ONLY)
def get_overdue_assignments() -> list[api.OverdueAssignment]:
    """Returns assignments past due date that are unsubmitted, sorted by most overdue first"""
    return api.get_overdue_assignments()


@tool(annotations=READ_ONLY)
def get_recent_activity(since: int | None = None) -> list[api.RecentActivity]:
    """Returns recent activity/updates across courses. Optionally specify 'since' as Unix timestamp (defaults to 7 days ago)"""
    return api.get_recent_activity(since)


@tool(annotations=READ_ONLY)
def get_course_announcements(courseid: int | None = None) -> list[api.CourseAnnouncement]:
    """Gets announcements from course news forums. Optionally filter by course ID"""
    return api.get_course_announcements(courseid)


@tool(annotations=READ_ONLY)
def get_course_health(courseid: int) -> api.CourseHealth:
    """Overall health check for a course: progress, grades, unsubmitted/overdue counts"""
    return api.get_course_health(courseid)


@tool(annotations=READ_ONLY)
def get_course_progress(courseid: int | None = None) -> list[api.CourseProgress]:
    """Progress/completion for courses. Optionally specify a course ID, or get all courses"""
    return api.get_course_progress(courseid)


@tool(annotations=READ_ONLY)
def get_study_load() -> api.StudyLoad:
    """Study load analysis showing assignment distribution by week, identifying heavy weeks"""
    return api.get_study_load()


@tool(annotations=READ_ONLY)
def daily_briefing() -> api.DailyBriefing:
    """Aggregated daily summary: overdue count, today's deadlines, recent grades, upcoming events, actionable tasks"""
    return api.daily_briefing()


@tool(annotations=READ_ONLY)
def weekly_review() -> api.WeeklyReview:
    """Aggregated weekly summary: submitted/graded counts, upcoming deadlines, overdue count, progress"""
    return api.weekly_review()


@tool(annotations=READ_ONLY)
def ask_moodle(question: str) -> api.MoodleAnswer:
    """Ask a natural language question about your Moodle data. Routes to the right data sources based on your question"""
    return api.ask_moodle(question)


@tool(annotations=READ_ONLY)
def analyze_assignment(assignid: int) -> api.AssignmentAnalysis:
    """Comprehensive analysis of an assignment: status, requirements, materials count, course progress, and deadline info"""
    return api.analyze_assignment(assignid)


@tool(annotations=READ_ONLY)
def extract_assignment_requirements(assignid: int) -> api.AssignmentRequirements:
    """Extract and structure requirements, deliverables, constraints, and evaluation criteria from an assignment description"""
    return api.extract_assignment_requirements(assignid)


@tool(annotations=READ_ONLY)
def find_relevant_materials(assignid: int) -> api.RelevantMaterials:
    """Find course content and search results relevant to a specific assignment, ranked by relevance"""
    return api.find_relevant_materials(assignid)


@tool(annotations=READ_ONLY)
def decompose_task(assignid: int) -> api.TaskDecomposition:
    """Break down an assignment into subtasks with estimated effort, dependencies, and critical path"""
    return api.decompose_task(assignid)


@tool(annotations=READ_ONLY)
def create_implementation_plan(assignid: int) -> api.ImplementationPlan:
    """Create a step-by-step implementation plan for completing an assignment, with timeline, resources, milestones, and risk factors"""
    return api.create_implementation_plan(assignid)


@mcp.custom_route(transport.HEALTH_PATH, methods=["GET"])
async def healthz(_request: Request) -> PlainTextResponse:
    """Liveness probe, served only by the HTTP transport."""
    return PlainTextResponse("ok")


# Tools that write to the server's disk or change Moodle state. Over HTTP the
# disk belongs to the remote host, and enrolment is not something to expose there.
HTTP_HIDDEN_TOOLS = ("download_course_file", "download_course_files", "self_enrol_course")


def hide_tools_for_http(server: MCPServer) -> None:
    for name in HTTP_HIDDEN_TOOLS:
        server.remove_tool(name)


def main():
    try:
        selected = transport.resolve_transport()
        if selected == transport.HTTP:
            http_config = transport.resolve_http_config()
        else:
            http_config = None
        cache.max_bytes()  # Fail fast on an invalid cache limit.
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)

    problems = moodle.check_configuration()
    if http_config is None:
        # stdio keeps its historical behaviour: start anyway, tools report errors.
        for problem in problems:
            logger.warning("Configuration: %s", problem)
        logger.info("Starting moodle-mcp server")
        mcp.run()
        return

    if problems:
        # A remote server must not run half-configured (e.g. token over plain http).
        for problem in problems:
            print(f"Configuration: {problem}", file=sys.stderr)
        sys.exit(1)
    if http_config.cf_access is None:
        if transport.is_loopback(http_config.host):
            logger.warning("Cloudflare Access verification is DISABLED "
                           "(MOODLE_MCP_CF_ACCESS_DISABLED=true); listening on loopback only")
        else:
            logger.warning(
                "Cloudflare Access verification is DISABLED (MOODLE_MCP_CF_ACCESS_DISABLED=true) "
                "and the server listens on %s:%d: anyone who can reach this port (LAN, other "
                "containers) can use it with your Moodle token. Only the tunnel's Access policy "
                "protects it.", http_config.host, http_config.port)
    else:
        logger.info("Cloudflare Access verification on: issuer %s, %d audience tag(s)%s",
                    http_config.cf_access.team_domain, len(http_config.cf_access.audiences),
                    ", email allowlist" if http_config.cf_access.allowed_emails else "")
    hide_tools_for_http(mcp)
    logger.info(
        "Starting moodle-mcp server over Streamable HTTP%s on %s:%d%s, allowed hosts: %s",
        " (stateless)" if http_config.stateless else "",
        http_config.host, http_config.port, transport.MCP_PATH,
        ", ".join(http_config.allowed_hosts),
    )
    transport.run_http(mcp, http_config)
