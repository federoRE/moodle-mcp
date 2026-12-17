[![MseeP.ai Security Assessment Badge](https://mseep.net/pr/loyaniu-moodle-mcp-badge.png)](https://mseep.ai/app/loyaniu-moodle-mcp)

# Moodle-MCP

> A Model Context Protocol (MCP) server implementation that provides capabilities to interact with Moodle LMS.

## Features

The server exposes the following tools.

### Courses & content

| Tool | Description |
| --- | --- |
| `get_my_courses` | Get all courses the current user is enrolled in |
| `get_course_content` | Get sections and modules for a specific course by its ID |
| `search_course_materials` | Search across all course materials by query string |
| `get_course_announcements` | Get announcements from course news forums, optionally filtered by course ID |
| `get_recent_activity` | Get recent activity and updates across courses since a given time |

### Course files

| Tool | Description |
| --- | --- |
| `list_course_files` | List downloadable files with module IDs, filenames, paths and sizes |
| `read_course_file` | Read the text of a PDF, PPTX, DOCX, plain text or source file, paginated (max 100,000 characters per call) |
| `view_course_page` | Show one page of a course PDF as an image, for formulas, diagrams and scans |
| `download_course_file` | Download one course file to a local directory; returns path, size and SHA-256 (stdio only) |
| `download_course_files` | Download all files of a course in one call; resumable, skips verified unchanged files (stdio only) |

### Course catalogue & enrolment

| Tool | Description |
| --- | --- |
| `search_courses` | Search the visible course catalogue, including courses you are not enrolled in |
| `get_course_enrolment_methods` | List a course's enrolment methods, availability and instance IDs |
| `get_self_enrolment_info` | Check a self-enrolment instance and whether it requires a key |
| `self_enrol_course` | Enrol the current user in a course, with an optional enrolment key (stdio only) |

Tools marked *stdio only* are hidden when the server runs over HTTP as a remote
connector: they write to the server's disk or change your enrolments.

### Assignments & deadlines

| Tool | Description |
| --- | --- |
| `get_assignments` | Get assignments for courses, optionally filtered by course IDs |
| `get_assignment_status` | Get submission and grading status for a specific assignment |
| `get_upcoming_deadlines` | Get upcoming assignment deadlines across all courses, sorted by due date |
| `get_overdue_assignments` | Get unsubmitted assignments past their due date, most overdue first |
| `get_actionable_tasks` | Get a prioritized list of tasks needing action, sorted by urgency |
| `analyze_assignment` | Analyze an assignment: status, requirements, materials, progress, deadline |
| `extract_assignment_requirements` | Extract requirements, deliverables, constraints, and evaluation criteria from an assignment |
| `find_relevant_materials` | Find course content relevant to an assignment, ranked by relevance |
| `decompose_task` | Break an assignment into subtasks with effort, dependencies, and critical path |
| `create_implementation_plan` | Build a step-by-step plan with timeline, resources, milestones, and risks |

### Grades & progress

| Tool | Description |
| --- | --- |
| `get_grades` | Get a grade overview for all courses, or detailed grades for one course |
| `get_course_progress` | Get progress and completion for one course or all courses |
| `get_course_health` | Health check for a course: progress, grades, unsubmitted and overdue counts |
| `get_study_load` | Analyze assignment distribution by week to identify heavy weeks |

### Aggregated overviews

| Tool | Description |
| --- | --- |
| `get_upcoming_events` | Get upcoming events from Moodle |
| `semester_dashboard` | Combined overview of courses, upcoming deadlines, and grades |
| `daily_briefing` | Daily summary of overdue count, today's deadlines, recent grades, events, and tasks |
| `weekly_review` | Weekly summary of submitted/graded counts, deadlines, overdue count, and progress |
| `ask_moodle` | Ask a natural language question and have it routed to the right data sources |

## Setup Instructions

### Method 1: Using `uvx` (recommended)

Go to Claude > Settings > Developer > Edit Config > claude_desktop_config.json to include the following

```json
{
  "mcpServers": {
    "moodle-mcp": {
      "command": "uvx",
      "args": ["moodle-mcp"],
      "env": {
        "MOODLE_URL": "https://{your-moodle-url}/webservice/rest/server.php",
        "MOODLE_TOKEN": "{your-moodle-token}"
      }
    }
  }
}
```

Restart Claude after changing the config or updating the server, so it picks up the new tools.

### Method 2: From a local clone, using the `mcp` CLI

1. Clone this repository and create your own `.env` file from `.env.example`
2. Run `uv sync` to install the dependencies, including the MCP CLI tools
3. Run `uv run mcp install main.py -f .env` to add the moodle-mcp server to the Claude app

## Authentication

### Getting your Moodle token

1. Navigate to your Moodle token management page `https://{your-moodle-url}/user/managetoken.php`
2. Use the token with `Moodle mobile web service` in the `Service` column
3. Add this token to your `.env` file, or to the `env` block of your Claude config

## Configuration

| Variable | Required | Description |
| --- | --- | --- |
| `MOODLE_URL` | yes | Your Moodle REST endpoint, `https://{your-moodle-url}/webservice/rest/server.php` |
| `MOODLE_TOKEN` | yes* | Your Moodle web service token |
| `MOODLE_TOKEN_FILE` | yes* | Alternative to `MOODLE_TOKEN`: path of a file holding the token (Docker/TrueNAS secret). Set only one of the two |
| `MOODLE_MCP_DOWNLOAD_DIR` | no | Default folder for course file downloads (default: `~/Downloads/moodle-mcp`) |
| `MOODLE_MCP_DEBUG_DIR` | no | Save the raw Moodle API responses there as JSON files, for debugging (tokens redacted). Unset by default, so nothing is written to disk |
| `MOODLE_MCP_CACHE_DIR` | no | Cache for `read_course_file` / `view_course_page` (default: `~/.cache/moodle-mcp`) |
| `MOODLE_MCP_CACHE_MAX_MB` | no | Cache size limit; least recently used files are evicted (default: `1024`) |
| `MOODLE_MCP_TRANSPORT` | no | `stdio` (default) or `streamable-http` (alias `http`) |
| `MOODLE_MCP_HOST` / `MOODLE_MCP_PORT` | no | HTTP bind address (default `127.0.0.1:8000`) |
| `MOODLE_MCP_ALLOWED_HOSTS` | HTTP† | Comma-separated `Host` values accepted on `/mcp` (DNS rebinding protection), e.g. the tunnel's public hostname |
| `MOODLE_MCP_ALLOWED_ORIGINS` | no | `Origin` values accepted on `/mcp` (default: `https://` + each allowed host) |
| `MOODLE_MCP_STATELESS_HTTP` | no | `true` (default): no MCP sessions, so no "Session not found" after idle periods |
| `MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN` | HTTP‡ | Cloudflare Access team domain, e.g. `myteam.cloudflareaccess.com` |
| `MOODLE_MCP_CF_ACCESS_AUD` | HTTP‡ | Application Audience (AUD) tag of the Access application |
| `MOODLE_MCP_CF_ACCESS_ALLOWED_EMAILS` | no | Only these identities (`email` claim) may call the server |
| `MOODLE_MCP_CF_ACCESS_DISABLED` | no | `true` turns the Access JWT check off (local tests, or relying on the tunnel alone) |

\* One of `MOODLE_TOKEN` / `MOODLE_TOKEN_FILE`. † Required when `MOODLE_MCP_HOST` is not loopback.
‡ Required over HTTP unless `MOODLE_MCP_CF_ACCESS_DISABLED=true`.

## Course file downloads

Downloads use Moodle's `/webservice/pluginfile.php` endpoint with token
authentication, so the token's service must permit file downloads (the
Moodle mobile web service does).

- Call `list_course_files(courseid)`, then `download_course_file(courseid, moduleid, filename, output_dir)`.
  For duplicate filenames in folder resources, also pass `filepath` from the listing.
- `download_course_files(courseid, output_dir)` downloads every file of a course in one call.
  A `moodle-downloads.json` manifest in the output folder records what was downloaded (without tokens),
  so repeating the call skips files whose source and local SHA-256 are unchanged and retries the ones that failed.
  Updated or locally edited files are kept, and the new version is saved next to them.
- Without `output_dir`, files go to `MOODLE_MCP_DOWNLOAD_DIR/<courseid>`
  (default `~/Downloads/moodle-mcp/<courseid>`).
- Existing files are never overwritten. Downloads are streamed, limited to 250 MiB per file and checked against
  Moodle's file size. Redirects are followed only within the Moodle site; a redirect to another host
  (e.g. an external object store) is refused, so the token never leaves your Moodle. Tokens are never
  returned by these tools.
- Only files exposed by the course contents API are downloaded: not external links, embedded page/forum
  attachments or video streams. Files deleted on Moodle are not deleted locally.

## Course catalogue & self enrolment

These tools need the token's service to allow `core_course_search_courses`,
`core_enrol_get_course_enrolment_methods`, `enrol_self_get_instance_info` and
`enrol_self_enrol_user` (all part of the Moodle mobile web service).

`self_enrol_course` changes your enrolments, so check `get_course_enrolment_methods`
first and pass an `instanceid` when a course has several self-enrolment options.
Moodle's course visibility, enrolment periods, capacity and key requirements still apply.
Enrolment requests use POST, and keys are never logged or saved. If a request times out,
check `get_my_courses` before retrying, because the enrolment may already have succeeded.

## Remote connector (claude.ai)

Besides stdio for Claude Desktop, the server can run over HTTP (Streamable HTTP on `/mcp`)
as a claude.ai custom connector, self-hosted (for example on a NAS) behind Cloudflare
Tunnel. The path of a request:

```
claude.ai ──► Cloudflare: [WAF, optional] ► Access + Managed OAuth ──► Tunnel ──► cloudflared (TrueNAS app)
                                                                                     │
                                          Moodle ◄── moodle-mcp (container, port 8765) ◄┘
```

Over HTTP:

- `download_course_file`, `download_course_files` and `self_enrol_course` are hidden; files
  are read with `read_course_file` and `view_course_page`.
- Every request must carry a valid Cloudflare Access JWT (header `Cf-Access-Jwt-Assertion`:
  signature, issuer, audience, expiry); without one the server answers 401. The check can
  be turned off with `MOODLE_MCP_CF_ACCESS_DISABLED=true`, but then anyone who can reach the
  port on your LAN can use the server with your token. Cloudflare advises enabling Managed
  OAuth only for MCP servers that validate the JWT.
- The server refuses to start with an insecure configuration (e.g. an `http://` `MOODLE_URL`).

The steps follow the current (December 2026) documentation of Cloudflare
([self-hosted Access apps](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/),
[Managed OAuth](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/managed-oauth/),
[tunnel routes](https://developers.cloudflare.com/cloudflare-one/networks/routes/add-routes/),
[WAF custom rules](https://developers.cloudflare.com/waf/custom-rules/)) and Claude
([custom connectors](https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp),
[authentication](https://claude.com/docs/connectors/building/authentication),
[Anthropic IP addresses](https://platform.claude.com/docs/en/api/ip-addresses)).
Menu labels may change: when in doubt, the linked documentation wins.

### 1. Cloudflare Access application (before the tunnel route)

Cloudflare recommends creating it before the route: until then the hostname is public.

1. Zero Trust → **Access controls** → **Applications** → **Create new application** →
   **Self-hosted and private**.
2. **Add public hostname**: `<your-subdomain>` on your domain, with no path (so Access
   covers the whole hostname, OAuth endpoints included).
3. **Access policies**: create an *Allow* policy with an *Include* → *Emails* →
   `<your-email>` rule. Pick an identity provider (the one-time PIN by email is fine).
4. Create the application, then open it again with **Edit**:
   - copy the **Application Audience (AUD) Tag** → `MOODLE_MCP_CF_ACCESS_AUD`;
   - the team domain (`<team>.cloudflareaccess.com`, in the Zero Trust settings) →
     `MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN`.
5. Still in **Edit** → **Advanced settings**: turn on **Managed OAuth** and add
   `https://claude.ai/api/mcp/auth_callback` to **Allowed redirect URIs** (keep dynamic
   client registration on: claude.ai uses it). Lifetimes recommended by Cloudflare:
   *Access token lifetime* 5–15 minutes, *Grant session duration* 1–2 weeks (how long you
   stay connected before logging in again). **Save**.

### 2. Container on TrueNAS

Start from the example file [`deploy/truenas-compose.example.yml`](deploy/truenas-compose.example.yml)
(it does not work as is: the steps are in the comments at the top of the file):

1. Copy it and replace every `<...>` placeholder: pool folder, Moodle host, public
   hostname, team domain, AUD tag, email.
2. Over SSH: create the folders on the pool and write the token to `secrets/moodle_token`
   (owner `568:568`, i.e. the *apps* user, mode `400`).
3. **Apps** → **Discover** → ⋮ → **Install via YAML**: name `moodle-mcp`, paste the
   filled-in file and save. The image is `ghcr.io/federore/moodle-mcp:<version>`, published
   by CI (see [Releases](#releases)); the file also shows the alternative that builds it on
   the NAS from a clone.
4. The container runs as user 568, with a read-only filesystem and no capabilities; it only
   writes to the `cache` folder. The token is neither in the image nor in the logs.

To update: change the image version in the app configuration (**Edit**) and save.

### 3. Route on the existing tunnel

1. Cloudflare dashboard → **Networking** → **Tunnels** → your tunnel → **Routes** →
   **Add route** → **Published application** (*Public Hostname* in the older UI).
2. Same `<your-subdomain>` and domain as the Access application; **Service URL**
   `http://<NAS-IP>:8765`. Do not set a different *HTTP Host Header*, or add it to
   `MOODLE_MCP_ALLOWED_HOSTS`.
3. Test: open `https://<your-subdomain>/healthz` in a browser. After the Access login it
   must show `ok`; from a private window, without logging in, it must not reach the server.

### 4. (Optional) WAF rule for Anthropic's IP ranges

Security → **Security rules** → **Create rule** → **Custom rules**, action **Block**,
expression (text editor mode):

```
(http.host eq "<your-subdomain>" and http.request.uri.path in {"/mcp" "/mcp/"}
 and not ip.src in {160.79.104.0/21 153.61.208.0/20})
```

- These are the ranges the [official page](https://platform.claude.com/docs/en/api/ip-addresses)
  lists for Anthropic's outbound connections (connectors come from `160.79.104.0/21` or
  `153.61.216.0/21`, which is inside `153.61.208.0/20`). With `160.79.104.0/21` alone,
  claude.ai would be blocked intermittently. Check the page again from time to time.
- The rule only covers `/mcp`: the login in your browser and the Access OAuth endpoints
  (`/.well-known/...`, authorization, token) stay reachable. Claude's documentation warns
  that a WAF in front of the authorization server can break the connection.
- With the rule on, MCP Inspector on your PC is blocked from the public URL: that is expected.
- The Free plan includes 5 custom rules.

### 5. Custom connector on claude.ai

1. Go to <https://claude.ai/customize/connectors> → **+ Add** → **Add custom connector**.
2. URL: `https://<your-subdomain>/mcp` → **Continue**, check the name.
3. Sign-in method: **OAuth** → **Automatic registration (DCR)**.
4. Connect: the Cloudflare Access login opens; sign in with `<your-email>`.
5. In a chat: **+** → **Connectors** and turn on *moodle-mcp*. The connector is also
   available in Claude Desktop and the mobile apps (calls always come from Anthropic's cloud).

To change the URL or sign-in method, remove the connector and add it again. The Free plan
allows one custom connector.

### Troubleshooting

| Symptom (container log) | Cause |
| --- | --- |
| `Rejected ... missing Cf-Access-Jwt-Assertion` | The request did not go through Access (route without an application, access from the LAN) |
| `invalid Cf-Access-Jwt-Assertion (InvalidAudienceError)` | `MOODLE_MCP_CF_ACCESS_AUD` does not match the application |
| `invalid Cf-Access-Jwt-Assertion (InvalidIssuerError)` | Wrong `MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN` |
| `identity not in MOODLE_MCP_CF_ACCESS_ALLOWED_EMAILS` (403) | Signed in with an email that is not in the list |
| `Invalid Host header` (421) | Hostname missing from `MOODLE_MCP_ALLOWED_HOSTS` |
| claude.ai does not finish connecting | Redirect URI missing in Managed OAuth, WAF rule too broad, or a URL other than `https://<your-subdomain>/mcp` |

### Local test with MCP Inspector

Without the tunnel, with JWT verification explicitly turned off:

```sh
MOODLE_MCP_TRANSPORT=http MOODLE_MCP_CF_ACCESS_DISABLED=true uv run moodle-mcp
npx @modelcontextprotocol/inspector   # Transport: Streamable HTTP, URL: http://localhost:8000/mcp
```

On Windows (PowerShell): `$env:MOODLE_MCP_TRANSPORT="http"; $env:MOODLE_MCP_CF_ACCESS_DISABLED="true"; uv run moodle-mcp`.

## Releases

The [`.github/workflows/docker.yml`](.github/workflows/docker.yml) workflow runs the tests
(Python 3.10 and 3.12) on every push and pull request and, only if they pass, publishes the
`ghcr.io/federore/moodle-mcp` image. The version is `version` in `pyproject.toml`:

| Push | What it publishes |
| --- | --- |
| `main` | `:latest`; if tag `v<version>` does not exist yet: tag, Release, `:X.Y.Z` and `:X.Y` |
| other branch with a new beta version (`X.Y.Z-beta.N`) | tag, pre-release and `:X.Y.Z-beta.N` |
| other branch with a stable version, pull request | tests only |
| manually created tag `vX.Y.Z` | `:X.Y.Z` (and the Release, if missing) |

To release: bump `version` in `pyproject.toml`, run `uv lock` and merge into `main`.
Existing tags are never moved. The image contains no credentials; after the first release,
check the package visibility on GitHub (profile → **Packages** → `moodle-mcp` →
**Package settings**): if it is private, the NAS needs `docker login ghcr.io`.
Dependabot proposes weekly updates for Actions, Python dependencies and the base image.

## Development

Run the offline test suite (Moodle API calls and file transfers are mocked; no account is needed):

```sh
uv run pytest
```

For available Moodle API functions, please refer to the [official documentation](https://docs.moodle.org/dev/Web_service_API_functions).
