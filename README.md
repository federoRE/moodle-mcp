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

## Connettore remoto (claude.ai)

Oltre allo stdio per Claude Desktop, il server può girare in HTTP (Streamable HTTP su
`/mcp`) come connettore personalizzato di claude.ai, ospitato sul NAS dietro Cloudflare
Tunnel. Il percorso di una richiesta:

```
claude.ai ──► Cloudflare: [WAF, opzionale] ► Access + Managed OAuth ──► Tunnel ──► cloudflared (app TrueNAS)
                                                                                     │
                                       Moodle ◄── moodle-mcp (container, porta 8765) ◄┘
```

In HTTP:

- `download_course_file`, `download_course_files` e `self_enrol_course` sono nascosti; i file
  si leggono con `read_course_file` e `view_course_page`.
- Ogni richiesta deve avere un JWT di Cloudflare Access valido (header
  `Cf-Access-Jwt-Assertion`: firma, issuer, audience, scadenza); senza, il server risponde 401.
  Si può disattivare con `MOODLE_MCP_CF_ACCESS_DISABLED=true`: allora chiunque raggiunga la
  porta dalla LAN può usare il server col tuo token. Cloudflare indica di abilitare Managed
  OAuth solo per server MCP che verificano il JWT.
- Il server non parte se la configurazione è insicura (es. `MOODLE_URL` in `http://`).

I passi seguono la documentazione attuale (dicembre 2026) di Cloudflare
([Access self-hosted](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/),
[Managed OAuth](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/managed-oauth/),
[route del tunnel](https://developers.cloudflare.com/cloudflare-one/networks/routes/add-routes/),
[WAF custom rules](https://developers.cloudflare.com/waf/custom-rules/)) e di Claude
([connettori personalizzati](https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp),
[autenticazione](https://claude.com/docs/connectors/building/authentication),
[IP di Anthropic](https://platform.claude.com/docs/en/api/ip-addresses)).
Le etichette dei menu possono cambiare: in caso di dubbio fa fede la documentazione linkata.

### 1. Applicazione Cloudflare Access (prima della route sul tunnel)

Cloudflare consiglia di crearla prima della route: senza, l'hostname è pubblico.

1. Zero Trust → **Access controls** → **Applications** → **Create new application** →
   **Self-hosted and private**.
2. **Add public hostname**: `<sottodominio>` sul tuo dominio, senza path (così Access copre
   tutto l'hostname, compresi gli endpoint OAuth).
3. **Access policies**: crea una policy *Allow* con regola *Include* → *Emails* →
   `<tua-email>`. Scegli un identity provider (va bene il codice monouso via email).
4. Crea l'applicazione, poi riaprila con **Edit**:
   - copia l'**Application Audience (AUD) Tag** → `MOODLE_MCP_CF_ACCESS_AUD`;
   - il team domain (`<team>.cloudflareaccess.com`, nelle impostazioni di Zero Trust) →
     `MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN`.
5. Sempre in **Edit** → **Advanced settings**: attiva **Managed OAuth** e in
   **Allowed redirect URIs** aggiungi `https://claude.ai/api/mcp/auth_callback`
   (lascia attiva la registrazione dinamica dei client, che claude.ai usa).
   Durate consigliate da Cloudflare: *Access token lifetime* 5–15 minuti, *Grant session
   duration* 1–2 settimane (quanto resti connesso prima di rifare il login). **Save**.

### 2. Container su TrueNAS

Parti dal file di esempio [`deploy/truenas-compose.example.yml`](deploy/truenas-compose.example.yml)
(non funziona così com'è: i passi sono nei commenti in testa al file):

1. Copialo e sostituisci tutti i segnaposto `<...>`: cartella sul pool, host di Moodle,
   hostname pubblico, team domain, AUD tag, email.
2. Via SSH: crea le cartelle sul pool e scrivi il token in `secrets/moodle_token`
   (proprietario `568:568`, cioè l'utente *apps*, permessi `400`).
3. **Apps** → **Discover** → ⋮ → **Install via YAML**: nome `moodle-mcp`, incolla il file
   compilato e salva.
   L'immagine è `ghcr.io/federore/moodle-mcp:<versione>`, pubblicata dalla CI (vedi
   [Rilascio](#rilascio)); nel file c'è anche l'alternativa che la costruisce sul NAS da un clone.
4. Il container gira come utente 568, con filesystem in sola lettura e nessuna capability;
   scrive solo nella cartella `cache`. Il token non è nell'immagine né nei log.

Aggiornare: cambia la versione dell'immagine nella configurazione dell'app (**Edit**) e salva.

### 3. Route sul tunnel esistente

1. Dashboard Cloudflare → **Networking** → **Tunnels** → il tuo tunnel → **Routes** →
   **Add route** → **Published application** (nella vecchia interfaccia: *Public Hostname*).
2. Stesso `<sottodominio>` e dominio dell'applicazione Access; **Service URL**
   `http://<IP-NAS>:8765`. Non impostare un *HTTP Host Header* diverso, oppure aggiungilo a
   `MOODLE_MCP_ALLOWED_HOSTS`.
3. Prova: apri `https://<sottodominio>/healthz` nel browser. Dopo il login di Access deve
   comparire `ok`; da una finestra anonima, senza login, non deve arrivare al server.

### 4. (Opzionale) Regola WAF sugli IP di Anthropic

Security → **Security rules** → **Create rule** → **Custom rules**, azione **Block**,
espressione (editor in modalità testo):

```
(http.host eq "<sottodominio>" and http.request.uri.path in {"/mcp" "/mcp/"}
 and not ip.src in {160.79.104.0/21 153.61.208.0/20})
```

- Gli intervalli sono quelli che la [pagina ufficiale](https://platform.claude.com/docs/en/api/ip-addresses)
  indica per le connessioni in uscita di Anthropic (i connettori arrivano da
  `160.79.104.0/21` o da `153.61.216.0/21`, che sta dentro `153.61.208.0/20`).
  Con il solo `160.79.104.0/21` claude.ai verrebbe bloccato a intermittenza. Ricontrolla la
  pagina ogni tanto.
- La regola copre solo `/mcp`: il login nel tuo browser e gli endpoint OAuth di Access
  (`/.well-known/...`, autorizzazione, token) restano raggiungibili. La documentazione di Claude
  avverte che un WAF davanti all'authorization server può rompere il collegamento.
- Con la regola attiva, MCP Inspector dal tuo PC verso l'URL pubblico viene bloccato: è atteso.
- Il piano Free ha 5 custom rules.

### 5. Connettore personalizzato su claude.ai

1. Vai su <https://claude.ai/customize/connectors> → **+ Add** → **Add custom connector**.
2. URL: `https://<sottodominio>/mcp` → **Continue**, controlla il nome.
3. Metodo di accesso: **OAuth** → **Automatic registration (DCR)**.
4. Connetti: si apre il login di Cloudflare Access; entra con `<tua-email>`.
5. In chat: **+** → **Connectors** e attiva *moodle-mcp*. Il connettore è disponibile anche
   in Claude Desktop e nell'app mobile (le chiamate partono sempre dal cloud di Anthropic).

Per cambiare URL o metodo di accesso va rimosso e aggiunto di nuovo. Sul piano Free si può
avere un solo connettore personalizzato.

### Problemi comuni

| Sintomo (log del container) | Causa |
| --- | --- |
| `Rejected ... missing Cf-Access-Jwt-Assertion` | La richiesta non è passata da Access (route senza applicazione, accesso dalla LAN) |
| `invalid Cf-Access-Jwt-Assertion (InvalidAudienceError)` | `MOODLE_MCP_CF_ACCESS_AUD` non corrisponde all'applicazione |
| `invalid Cf-Access-Jwt-Assertion (InvalidIssuerError)` | `MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN` sbagliato |
| `identity not in MOODLE_MCP_CF_ACCESS_ALLOWED_EMAILS` (403) | Email diversa da quella in lista |
| `Invalid Host header` (421) | Hostname mancante in `MOODLE_MCP_ALLOWED_HOSTS` |
| claude.ai non completa il collegamento | Redirect URI mancante in Managed OAuth, regola WAF troppo ampia, o URL inserito diverso da `https://<sottodominio>/mcp` |

### Prova in locale con MCP Inspector

Senza tunnel, con la verifica del JWT disattivata esplicitamente:

```sh
MOODLE_MCP_TRANSPORT=http MOODLE_MCP_CF_ACCESS_DISABLED=true uv run moodle-mcp
npx @modelcontextprotocol/inspector   # Transport: Streamable HTTP, URL: http://localhost:8000/mcp
```

Su Windows (PowerShell): `$env:MOODLE_MCP_TRANSPORT="http"; $env:MOODLE_MCP_CF_ACCESS_DISABLED="true"; uv run moodle-mcp`.

## Rilascio

Il workflow [`.github/workflows/docker.yml`](.github/workflows/docker.yml) esegue i test
(Python 3.10 e 3.12) a ogni push e pull request e, solo se passano, pubblica l'immagine
`ghcr.io/federore/moodle-mcp`. La versione è quella di `version` in `pyproject.toml`:

| Push | Cosa pubblica |
| --- | --- |
| `main` | `:latest`; se il tag `v<version>` non esiste ancora: tag, Release, `:X.Y.Z` e `:X.Y` |
| altro branch con versione beta (`X.Y.Z-beta.N`) nuova | tag, pre-release e `:X.Y.Z-beta.N` |
| altro branch con versione stabile, pull request | solo test |
| tag `vX.Y.Z` creato a mano | `:X.Y.Z` (e Release, se manca) |

Per rilasciare: alza `version` in `pyproject.toml`, esegui `uv lock` e fai merge su `main`.
I tag esistenti non vengono mai spostati. L'immagine non contiene credenziali; al primo
rilascio controlla la visibilità del package su GitHub (profilo → **Packages** →
`moodle-mcp` → **Package settings**): se è privato, il NAS deve fare `docker login ghcr.io`.
Dependabot propone ogni settimana gli aggiornamenti di Actions, dipendenze Python e immagine base.

## Development

Run the offline test suite (Moodle API calls and file transfers are mocked; no account is needed):

```sh
uv run pytest
```

For available Moodle API functions, please refer to the [official documentation](https://docs.moodle.org/dev/Web_service_API_functions).
