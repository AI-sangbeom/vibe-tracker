# Vibe Tracker

A web app that shows a repository's **issues, commits, features and pull requests** in one place.

Register a Git repository and the app pulls and analyzes it on a schedule. It shows:

- the repository's feature docs (`docs/features/`) as a feature map
- issue records, read from GitHub Issues (or `docs/issues/ISS-<number>.md` for issues that are only in files), and the commits that closed them (an `Issue: ISS-<number>` line) as an issue map
- which issues are bugs (**BUG**) and which are new features (**FEA**); both use the same `ISS-<number>`
- the GitHub pull requests linked to each issue
- the order in which the code runs, read from the Python, JavaScript and TypeScript source, as a workflow map
- your research notes next to the code: questions, papers, experiments, conclusions, reports, and mind maps or diagrams you draw

Pick an issue to see its commit diffs and pull requests, or ask for an AI briefing.

![Feature map of a demo repository: areas and features with open and closed issue counts](docs/images/feature-map.webp)

The user interface is in Korean and English; switch at the top right. The **[guide](docs/guide.md)** explains each screen, with screenshots.

## Pages

| Path           | Page                                                 |
| -------------- | ---------------------------------------------------- |
| `/workflow`    | Workflow mind map: what the code runs, in order (Python, JavaScript, TypeScript). The app opens here. |
| `/featuremap`  | Feature mind map                                     |
| `/mindmap`     | Issue mind map                                       |
| `/workspace`   | Work details: issue, commit diffs, PRs, AI briefing  |
| `/research`    | Research notebook: notes, questions, papers, experiments and mind maps |

### Research notebook

Press **+ New note** in **Research notebook** and write freely, or pick a template: research question, paper or experiment.
**Draw a mind map** opens a drawing window for mind maps, workflows and model structures, with shapes, arrows and images.
Add hypotheses and experiments under a question, and select experiments with **Compare** to link the evidence to a conclusion.
Personal entries stay in this browser. Anyone with server access can edit or delete team entries.
Deleting an experiment removes its evidence links while keeping the conclusions. Deletion is permanent.

For automatic capture, download `vibe_run.py` from **Track a run** and prefix your usual command
with `python vibe_run.py --`, for example `python vibe_run.py -- python train.py --lr 0.001`.
Import the resulting JSON from `~/vibe-runs`. Review command arguments and log output for
sensitive content before sharing. The [guide](docs/guide.md#7-keep-a-research-notebook) shows how to use the page,
and the [feature doc](docs/features/research.md) has the details (in Korean).

Search past runs, filter failures, or copy a reviewed personal record to the team.
Add papers via DOI, arXiv ID or a text PDF (requires `pypdf`). Create daily or weekly drafts
from notebook entries and recent commits. AI summarization sends the reviewed draft to the configured
provider only when requested. Use `--dataset "sample v1" --data-file manifest.csv` before `--`
to record a dataset label and file hash. Run the tracker in the same Python environment as the experiment.

## Install and run

Requires Python 3.8 or later and `git`. Claude needs Python 3.10 or later, because the Anthropic SDK does. So does the workflow map for JavaScript and TypeScript, because the parser it uses (tree-sitter) does.

```bash
git clone https://github.com/AI-sangbeom/vibe-tracker.git
cd vibe-tracker
python install.py
```

This installs the packages and adds the `vibetracker` command to your zsh and bash settings (`~/.zshrc`, `~/.bashrc`). Open a new terminal and start the app from any folder:

```bash
vibetracker                       # start in the background and open the browser
vibetracker --port 9000 --local   # the same, with any of the options below
vibetracker restart               # stop it and start it again with the same options
vibetracker stop                  # stop it
vibetracker log                   # follow the log (Ctrl+C to leave; the app keeps running)
```

The app keeps running after you close the terminal. It does not start by itself after a reboot.
Run `python install.py` again if you move the folder or change the Python you use. To remove the command, delete the lines between the two `vibe-tracker` marks in those files.

To run it in the terminal instead, or on Windows, where `install.py` only installs the packages:

```bash
python vibe_tracker_app.py                           # this PC only, on port 8000
python vibe_tracker_app.py --port 9000               # also reachable from other PCs on the network (no password)
python vibe_tracker_app.py --port 9000 --pw 'secret' # ask other PCs for this password
python vibe_tracker_app.py --port 9000 --local       # another port, this PC only
```

On start, the terminal prints the address to open, and the password if you set one.

> With `--port` and no password, anyone on the same network can read the code of your repositories, change settings and delete repositories from the app.
> Set one with `--pw`, or add `--local`, on any network you don't fully trust.

`--pw` applies to that run only. To keep a password, set `VIBE_TRACKER_PASSWORD` instead. That is also safer on a computer that others use, because they can see `--pw` in the list of running programs.

> Do not run it with `uvicorn --reload`. When a sync pulls new commits, the server restarts and the sync is cut off.
> After editing a `.py` file, restart the app yourself. After editing only `static/`, refreshing the browser is enough.

## Usage

1. Press **+ Connect a repository** in the sidebar and enter one of:
   - a Git URL (`https://…` or `git@…`): the app clones it into the data folder.
   - a local folder path (a folder with `.git`): the app reads that folder in place, without cloning.
2. For private repositories or to see pull requests, press **Settings** in the **Token** row of the sidebar and add a GitHub token.
   For viewing, grant read access to Contents, Issues and Pull requests.
3. Repositories sync automatically every 5 minutes. To sync one right away, press **Sync now** at the top of the sidebar.
   Switch branches at the top of the sidebar too, and switch repositories in the list below.
   Issues come from GitHub Issues with the `이슈 기록` label and an `[ISS-<number>]` title, so issues made on other branches show up too.
   GitHub is the source: when an issue is also in a file or a closing commit, the GitHub title and status win.
   When GitHub can't be read, the app shows what it last read and says why in the sidebar.
4. A repository without feature docs has two options:
   - Have AI write a draft of the feature docs. The draft is stored in the data folder, not in the repository.
   - Download the **doc bundle** and add it to the repository. It contains `docs/features/`, `docs/issues.md`, `AGENTS.md`, the issue tool `tools/docs/issues.py` and a GitHub Actions workflow.
     The working rules for a repository with the bundle are in the bundle's `AGENTS.md`.

## Comment and edit issues from localhost

Open the app on the computer running the server. Set a repository token with **Settings** in the **Token** row of the sidebar, or use `GITHUB_TOKEN`.

- Open **GitHub comments** on a linked issue or expand the comments in a PR to read and post conversation comments. Posting needs Issues or Pull requests write access.
- **+ New issue** records a bug or a new feature, in this app only or as a GitHub issue. For a GitHub issue, you review its number, labels and content before it is sent. It needs Issues write access.
- **Edit GitHub issue** on a linked issue changes its title, status label, each section of the body and the linked commits. You review the changes before they are sent, and nothing is sent if the issue changed on GitHub in the meantime. It needs Issues write access. The app never uploads code or commits, so the token does not need Contents write access.

## Configuration (environment variables)

All optional.

| Variable                                                        | Description                                                                                                                                |
| --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `VIBE_TRACKER_PASSWORD`                                         | Password for connecting from other PCs. `--pw` comes first. If neither is set, no password is asked.                                       |
| `VIBE_TRACKER_DATA_DIR`                                         | Location of the data folder (default `.vibe_tracker_data/`)                                                                                |
| `GITHUB_TOKEN`                                                  | GitHub token used when a repository has no token of its own                                                                                |
| `GEMINI_API_KEY` · `OPENAI_API_KEY` · `ANTHROPIC_API_KEY`       | Keys for AI briefings and feature doc drafts. They can also be set in the AI settings on the page.                                         |
| `VIBE_GEMINI_MODEL` · `VIBE_OPENAI_MODEL` · `VIBE_CLAUDE_MODEL` | Model names to use (defaults are in `tracker/ai_client.py`)                                                                                |

## Security

- If you set a password (`--pw` or `VIBE_TRACKER_PASSWORD`), requests from anywhere other than this PC (`127.0.0.1`) must give it (HTTP Basic; any user name works). Without one, an app started with `--port` is open to the whole network.
- Tokens and API keys are masked as `***` in server logs, error messages and the page.
- The data folder (`.vibe_tracker_data/`) holds the database (including saved tokens) and the cloned repositories. It is excluded from commits by `.gitignore`. **Do not share this folder.**

## Layout

```
install.py            installs the packages and adds the vibetracker command
vibetracker.sh        starts and stops the app in the background
vibe_tracker_app.py   creates and starts the app, nothing else
tracker/              server code (module list in tracker/__init__.py)
  routes.py           HTTP routes (pages and /api)
  repo_sync.py        syncing and the sync schedule
  git_analyzer.py     repository analysis, issue linking
  code_flow.py        reads code into the workflow map, one reader per language
  flow_python.py      the Python reader
  flow_js.py          the JavaScript and TypeScript reader (js_tree.py parses the files)
  flow_graph.py       what the readers share, and how to add a language
  research.py         paper text, recent commits and AI summaries for the research notebook
  run_trace.py        places error logs and run recordings on the map
  work_folder.py      finds a step in your own folder for VS Code
  tools/              the recorders people download: vibe_record.py (Python), vibe_record_web.py (browser pages)
  github_client.py    GitHub API and pull request details
  github_actions.py   issue and PR comments, creating and editing issues
  kit_update.py       adds the new parts of the bundle to a work folder that already uses it
  update_check.py     checks for a new release of this app
  app_update.py       installs a new release and restarts the server
  ai_client.py        Gemini, OpenAI and Claude calls
  doc_kit.py, kit/    templates for the doc bundle added to repositories
  security.py         password, token masking
static/               the pages (HTML, JS, CSS), and vibe_run.py, the script people download to track an experiment
tests/                tests
docs/                 guide and screenshots
```

## Tests

```bash
python -m unittest discover -s tests
```

## Updates

When a newer release is out, a notice appears in the middle of the top bar. Click it and press **Update now**: the app gets the release, installs any packages it needs, restarts with the options you started it with, and reloads the page.

This works from a browser on the PC that runs the app, when you got the app with `git clone` and started it with `vibetracker` or `python vibe_tracker_app.py`. Otherwise the notice opens the release notes.
Nothing in the app folder changes if you edited its files, have commits of your own there, or the new version does not start on your PC; the page says why.

To check, the app reads the latest release of this repository from GitHub, once when it starts and then once a day after midnight, without a token. Without internet access it shows nothing. `vibetracker` and `vibetracker restart` also tell you in the terminal, and a page that is already open shows the notice within a minute.

Before tagging a release, set `APP_VERSION` in `tracker/config.py` to the new tag.

## License

MIT License. Copyright (c) 2026 Sangbeom Lee. See [LICENSE](LICENSE) for the full text.
