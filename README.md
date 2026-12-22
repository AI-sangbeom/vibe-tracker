# Vibe Tracker

A web app that shows a repository's **issues, commits, features and pull requests** in one place.

Register a Git repository and the app pulls and analyzes it on a schedule. It shows:

- the repository's feature docs (`docs/features/`) as a feature map
- issue records, read from GitHub Issues (or `docs/issues/ISS-<number>.md` for issues that are only in files), and the commits that closed them (an `Issue: ISS-<number>` line) as an issue map
- the GitHub pull requests linked to each issue
- the order in which the code runs, read from the Python source, as a workflow map

Pick an issue to see its commit diffs and pull requests, or ask for an AI briefing.

![Feature map of a demo repository: areas and features with open and closed issue counts](docs/images/feature-map.webp)

The user interface is in Korean and English; switch at the top right. The **[guide](docs/guide.md)** explains each screen, with screenshots.

## Pages

| Path           | Page                                                 |
| -------------- | ---------------------------------------------------- |
| `/`            | Feature mind map (main page)                         |
| `/mindmap`     | Issue mind map                                       |
| `/workflow`    | Workflow mind map: what the code runs, in order (Python) |
| `/workspace`   | Work details: issue, commit diffs, PRs, AI briefing  |

## Install and run

Requires Python 3.8 or later and `git`. Claude needs Python 3.10 or later, because the Anthropic SDK does.

```bash
pip install -r requirements.txt

python vibe_tracker_app.py               # reachable from other PCs on the network (password required)
python vibe_tracker_app.py --local       # this PC only
python vibe_tracker_app.py --port 9000   # change the port (default 8000)
```

On start, the terminal prints the address to open, plus the password that other PCs need to connect.

> Do not run it with `uvicorn --reload`. When a sync pulls new commits, the server restarts and the sync is cut off.
> After editing a `.py` file, restart the app yourself. After editing only `static/`, refreshing the browser is enough.

## Usage

1. Register a repository from the page. Enter one of:
   - a Git URL (`https://…` or `git@…`): the app clones it into the data folder.
   - a local folder path (a folder with `.git`): the app reads that folder in place, without cloning.
2. For private repositories or to see pull requests, add a GitHub token in the repository's branch and token settings (**Branch & token settings**).
   The token needs read access to Contents, Issues and Pull requests.
3. Repositories sync automatically every 5 minutes. To sync one right away, open **Branch & token settings** on the work details page and press **Switch branch & sync**.
   Issues come from GitHub Issues with the `이슈 기록` label and an `[ISS-<number>]` title, so issues made on other branches show up too.
   GitHub is the source: when an issue is also in a file or a closing commit, the GitHub title and status win.
   When GitHub can't be read, the app shows what it last read and says why in the sidebar.
4. A repository without feature docs has two options:
   - Have AI write a draft of the feature docs. The draft is stored in the data folder, not in the repository.
   - Download the **doc bundle** and add it to the repository. It contains `docs/features/`, `docs/issues.md`, `AGENTS.md`, the issue tool `tools/docs/issues.py` and a GitHub Actions workflow.
     The working rules for a repository with the bundle are in the bundle's `AGENTS.md`.

## Configuration (environment variables)

All optional.

| Variable                                                        | Description                                                                                                                                |
| --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `VIBE_TRACKER_PASSWORD`                                         | Password for connecting from other PCs. If unset, the app reads `access_password.txt` in the data folder, and creates it if it is missing. |
| `VIBE_TRACKER_DATA_DIR`                                         | Location of the data folder (default `.vibe_tracker_data/`)                                                                                |
| `GITHUB_TOKEN`                                                  | GitHub token used when a repository has no token of its own                                                                                |
| `GEMINI_API_KEY` · `OPENAI_API_KEY` · `ANTHROPIC_API_KEY`       | Keys for AI briefings and feature doc drafts. They can also be set in the AI settings on the page.                                         |
| `VIBE_GEMINI_MODEL` · `VIBE_OPENAI_MODEL` · `VIBE_CLAUDE_MODEL` | Model names to use (defaults are in `tracker/ai_client.py`)                                                                                |

## Security

- Requests from anywhere other than this PC (`127.0.0.1`) must give the password (HTTP Basic; any user name works).
- Tokens and API keys are masked as `***` in server logs, error messages and the page.
- The data folder (`.vibe_tracker_data/`) holds the database (including saved tokens), the password and the cloned repositories. It is excluded from commits by `.gitignore`. **Do not share this folder.**

## Layout

```
vibe_tracker_app.py   creates and starts the app, nothing else
tracker/              server code (module list in tracker/__init__.py)
  routes.py           HTTP routes (pages and /api)
  repo_sync.py        syncing and the sync schedule
  git_analyzer.py     repository analysis, issue linking
  code_flow.py        reads Python code into the workflow map
  run_trace.py        places error logs and run recordings on the map
  work_folder.py      finds a step in your own folder for VS Code
  tools/              vibe_record.py, the recorder people download
  github_client.py    reads GitHub pull requests (read-only)
  update_check.py     checks for a new release of this app
  ai_client.py        Gemini, OpenAI and Claude calls
  doc_kit.py, kit/    templates for the doc bundle added to repositories
  security.py         password, token masking
static/               the pages (HTML, JS, CSS)
tests/                tests
docs/                 guide and screenshots
```

## Tests

```bash
python -m unittest discover -s tests
```

## Updates

When a newer release is out, a notice appears in the middle of the top bar. Click it to see what changed and how to update.
To check, the app reads the latest release of this repository from GitHub, at most once an hour and without a token. Without internet access it shows nothing.

Before tagging a release, set `APP_VERSION` in `tracker/config.py` to the new tag.

## License

MIT License. Copyright (c) 2026 Sangbeom Lee. See [LICENSE](LICENSE) for the full text.
