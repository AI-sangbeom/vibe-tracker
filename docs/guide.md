# Vibe Tracker guide

This guide goes through the app screen by screen. To install and start it, see the [README](../README.md#install-and-run).

The app starts in Korean. Press **English** at the top right to switch, and **한국어** to go back. The choice applies to every page and is kept in this browser. This guide uses the English labels. The screenshots use made-up demo repositories (`example/shop-demo` and `example/notes-api`).

The app translates its own text, not yours: issues, commits and feature docs appear in the language they were written in.

1. [Connect a repository](#1-connect-a-repository)
2. [Read the feature map](#2-read-the-feature-map)
3. [Add feature docs if the map is empty](#3-add-feature-docs-if-the-map-is-empty)
4. [See how issues relate](#4-see-how-issues-relate)
5. [Work through an issue](#5-work-through-an-issue)
6. [Check commits, files and pull requests](#6-check-commits-files-and-pull-requests)
7. [Keep a research notebook](#7-keep-a-research-notebook)
8. [Troubleshooting](#8-troubleshooting)

## 1. Connect a repository

<img src="images/sidebar.webp" width="300" alt="Sidebar with the current repository, its branch, work folder and token, and the list of repositories to switch to">

Press **+ Connect a repository** in the sidebar and fill in the window that opens. If the sidebar is closed, open it with **☰**; it stays open or closed on every page.

1. Enter a Git URL, or the path of a folder on the PC that runs the app.
2. Enter a branch if you don't want the default one.
3. For a private repository, enter a GitHub token with read access to Contents, Issues and Pull requests.
4. Press **Save and start tracking**.

The first sync can take a minute or two for a large repository. After that, the app syncs every 5 minutes.

To switch branches, pick one under **Switch branch** at the top of the sidebar and press **Change**. If you connected a local folder, this also switches the branch in that folder. To switch repositories, click one under **Switch repository**. To change their order, hold one for about a second and drag it. The order is kept in this browser. **Settings** in the **Token** row, below the work folder, saves a GitHub token and starts a sync. **Sync now** syncs right away. The **Refresh** icon next to the repository name reloads what is already synced. The sidebar is on every page.

To open code in VS Code from the maps, connect the folder you work in under **Work folder**, just below the branch. The app draws the maps from its own copy of the repository, so it needs to know where yours is. This shows only in a browser on the PC that runs the app, and not for a repository you added as a local folder, because that folder is used as it is.

If the repository uses the working rules this app made (`AGENTS.md`, `docs/issues.md`, the issue tool and its GitHub Actions workflow), a new version of the app can bring new rules. A **Working rules** row with **Update available** then appears under the token. **Apply** first shows what will change in each file. Only the new parts are added, and your own changes stay. Parts that overlap your changes are listed for you to copy. The app does not commit: check the files and commit them yourself. The files as they were before are kept in `kit_backup/` in the app's data folder.

**Delete** removes a repository from the app, along with the notes, sign-offs and links you saved for it. The repository on GitHub, or your local folder, is not touched.

## 2. Read the feature map

Open **Feature map** at the top left. It shows the repository in the middle, its areas around it, and the features of each area on the outside.

![Feature map of the demo shop, with five areas and issue counts on the features](images/feature-map.webp)

- An **orange** number counts open issues, and a **gray** number counts closed ones.
- Click an area to fold or unfold it.
- **Only features with issues** shows only the features that have issues.
- The panel on the right lists the features with open issues.

On all three maps, hold **Ctrl** and turn the mouse wheel to zoom, and drag with the right mouse button to move around. **Fit all** fits the whole map in the window again.

Drag the edge of the right-hand panel to change its width; double-click the edge to go back to the default. The small **›** button on the edge closes the panel, and **‹** opens it again. All three maps share the width and whether it is open.

Click a feature to see its details:

<img src="images/feature-detail.webp" width="380" alt="Details of the Coupon codes feature: summary, settings, issues, related features and code">

From top to bottom: what the feature does, whether it is in use and its default value, its issues, related features and code files. Features are related when they share an issue or code.

Clicking a feature also unfolds its code files on the map; click it again to fold them. **Show all code** unfolds the files of every feature. Click a file to see the features that use it, its issues and recent commits. **View on the workflow map** opens a Python, JavaScript or TypeScript file on the workflow map.

### Jump from a box

On any of the three maps, right-click a box for a short list of what the right-hand panel shows for it: issues, related features, code, next steps. Click an entry to go there. Dragging with the right button still moves the map.

![Right-click list for the Coupon codes feature: ways to open its document, its issues, related features and code](images/box-menu.webp)

On the feature map and the workflow map, each file can be opened in three ways, from this list or from the panel:

| Choice | What opens |
|---|---|
| **Open the file here** | The committed file in a window on this page, at the feature's heading or the function |
| **Open in VS Code** | The file in your own folder. Connect the folder in the sidebar, or enter it the first time you press this. Works only in a browser on the PC that runs the app. |
| **Open on GitHub** | The file on GitHub in a new tab |

### Follow what the code runs

The app opens on the **Workflow map**, the first tab at the top left. The boxes around the repository are its entry points: scripts, commands and files with HTTP routes. Outward from there are the functions they call, numbered in the order they appear in the code. The largest flow is open at first.

![Workflow map of the demo shop's nightly job, with numbered steps in the colors of their feature areas](images/workflow-map.webp)

- Click a box to unfold its steps. Click the selected box again to fold it.
- Labels show when a step runs: **Loop** in a loop, **If** only under a condition, **One of** one of several candidates, **Separate** in another thread or task, **Callback** passed on to be called later, **By name** built from a registered name, **External** called by an external package, **Finally** always at the end, **Error** after an error.
- The panel on the right shows the step's description, condition, code location and next steps, and the features, issues and recent commits of its file.
- Search finds steps that are still folded. Press Enter to go to the first result.
- **Show small functions** adds short helper functions, which are hidden at first.
- Boxes have the color of their feature area, the same as on the feature map. Gray means the feature docs do not list that file.
- Click an area in the panel on the right to unfold only its steps and fold the rest. Ctrl+click picks several areas. A number such as **+5** on a box is how many of its steps are hidden; click the box to see them.
- **Unfold automatically**, next to the area list title, turns this unfolding on or off. When off, nothing unfolds: the area's boxes and the boxes that lead to them stand out, and a colored dot on a folded box means the area is inside it. The choice is kept in this browser.
- Press Esc to cancel everything you picked. Boxes go back to how they were unfolded before you picked an area.

The names come from docstrings, or from the comment above a function. The app reads the code without running it and uses no AI. It leaves out calls inside external packages and functions whose name is only known at run time. For Python, a [run recording](#debug-on-the-workflow-map) adds those.

For Python, the map also follows code that is not called directly:

- **By name**: classes registered with a decorator such as `@HOOKS.register_module()` and named in a config or in code, as in `dict(type='MyHook')`. Where a program starts from a config, the map connects what every Python config file in the repository names, so one run may use only some of it. Names in YAML and JSON configs are not read.
- **External**: methods that an external package calls on a class that inherits from it, such as a thread's `run`, a training hook or an HTTP handler.

To see what the map could not connect, click the repository box in the middle. **Functions not connected to the map**, at the bottom of the panel on the right, lists them by file. They may be unused, or called in a way that reading the code cannot find.

It reads Python, and JavaScript and TypeScript, including JSX and the scripts inside HTML pages. A repository that mixes them gets one map. When a page calls an address such as `/api/items/3` and the same repository has the server function for it, the step is marked **Request** and the map continues into the server code, also from JavaScript to Python.

### Debug on the workflow map

Press **Debug** on the workflow map.

![Workflow map with an error log on it: the steps the error went through are outlined and the step where it broke is red](images/workflow-error.webp)

| Tab | What to do | What you see |
|---|---|---|
| **Error log** | Paste a log with a Python `Traceback` or a JavaScript error and its `at …` lines, from Node or the browser console, or choose the log file | The steps the error went through and where it broke. Repeats of the same error are counted together. |
| **Run recording** | Record a run as below, then choose the file | The steps that ran and how often, and for Python how long they took. Steps that did not run are faded. |

**Clear marks** removes the marks. Logs and recordings stay in this browser tab; the app does not save them. Opening VS Code works only in a browser on the PC that runs the app.

A recording covers either a Python program or a browser page. Steps of the other kind are not marked.

**Python program**: download `vibe_record.py` from the **Run recording** tab, put it in the repository folder, and run your program through it:

```bash
python vibe_record.py scripts/run.py --your --options
```

For a Streamlit page, run `python vibe_record.py -m streamlit run scripts/app.py` in place of `streamlit run scripts/app.py`.

It needs Python 3.8 or newer and no packages. When the program ends, a `vibe_run_….json` file is in the folder you ran it from. The file holds function names, call counts, times and error messages, not the values passed to functions.

> The program runs slower while it is recorded: code that makes very many small calls took up to about 30 times longer on Python 3.10. On 3.12 a heavy case took about 3 times longer. **Do not record while a robot or other machine is moving.** Child processes are not recorded.

Reading the code cannot find a function whose name is only known at run time, for example one named in a YAML file. If such a function ran, the recording adds it to the map under the function that called it, with the label **From the run**. It comes last and has no number, because the recording does not hold the order. The steps it calls are added too. The panel on the right lists what was added, and **Clear marks** removes it. This works for Python only: a browser does not record which function called which.

**Browser page**: download `vibe_record_web.py` from the same tab. Start your development server, then run the tool with the address of your page (5173 is only an example):

```bash
python vibe_record_web.py http://localhost:5173
```

A separate browser window opens. Do what you want to record there, then close the window or press Ctrl+C to get the `vibe_run_….json` file. The tool needs Python 3.8 or newer and Chrome, Edge, Chromium or Brave, and no packages.

- The window starts with an empty profile, so sign in again. To keep the sign-in for next time, add `--profile some-folder`.
- The count on a box is how often that function ran in total, not how often it was reached along that path. React runs components twice in development when StrictMode is on.
- TypeScript and JSX lines are found through source maps. Development servers provide them. A production build needs them turned on, for example `build.sourcemap` in Vite.
- The file holds function names, call counts, the lines that did not run and error messages. It does not hold variable values, typed text, cookies or the part of an address after `?`.

## 3. Add feature docs if the map is empty

The map is drawn from the files in the repository's `docs/features/` folder. A repository without them shows this:

![Empty feature map with a button for creating feature docs](images/no-feature-docs.webp)

Press **Create** and choose one:

| Choice | What happens |
|---|---|
| **Automatic** | AI writes a draft and the map is drawn from it. Needs a Gemini, OpenAI or Claude API key. The draft stays in the app until you download it and commit it to the repository. |
| **Manual guide** | Gives you a starter bundle to download and a request to paste into an AI coding tool. No API key needed. |

The files keep Korean headings and field names (such as `분류` and `기본값`) in both languages, because the app reads the docs by them. When the app is in English, the rest of an automatic draft is written in English.

> Automatic creation sends the README, file names, document headings, config files and code declarations (functions, classes, constants) to the AI provider. Code inside functions, secret files such as `.env`, and lines with keys or passwords are not sent.

## 4. See how issues relate

Open **Issue map** at the top left. Each box is an issue or a pull request.

![Issue map with issue ISS-007 selected, showing its linked issue and pull request](images/issue-map.webp)

| Line | Meaning |
|---|---|
| Gray, dashed | Link between issues, found by the app: one mentions the other, or they share a feature or code |
| Green, solid | Link between issues, added by a person |
| Solid, to a PR box | The pull request mentions the issue or contains its commits |
| Dotted, to a PR box | An open pull request changes the same code as the issue |

The lines of the selected box are highlighted in the accent color.

- **Open only** shows only open issues, and **Not signed off only** only issues nobody has signed off yet.
- The **PR** menu sets which pull requests appear.
- Drag a box to move it. **Tidy up** puts everything back in order.

### Link two issues yourself

Drag the **+** on one issue onto another. Then write why they are related under **Why they are linked** and press **Save reason**. **Remove link** removes a link, including one the app found.

<img src="images/issue-link.webp" width="380" alt="Panel for a link between two issues, with the reason and buttons to save or remove it">

## 5. Work through an issue

Open **Work details** at the top left, or click an issue on the feature map.

![Work details page: issue list on the left, the content of the selected issue on the right](images/workspace-issues.webp)

The numbers at the top are all issues, the share signed off, the issues not signed off yet, and hotspot files (files touched by two or more issues, Markdown files not counted).

Drag the bar between the list and the details to change their widths; double-click it to go back to the default. All five tabs share the width, and it is kept in this browser.

**Theme** at the top right switches between three dark themes and a light one (**Light**). The choice applies to every page and is kept in this browser.

When a newer version of the app is out, **Update to** and its number appear in the middle of the top bar. Click it and press **Update now** to install it: the server restarts and the page reloads by itself. On another PC, or if you did not get the app with `git clone`, it opens the release notes instead.

Narrow the list with the controls above it. They work together, and stay as you set them in this browser:

- **All / Open / Closed** picks the status.
- **Kind** picks bugs or new features. Issues are marked **BUG** or **FEA** (feature) in the list, and both use the same `ISS-<number>`. On GitHub, a new feature has the `기능 추가` or `enhancement` label.
- **By** picks who opened the issue. For an issue that was copied to GitHub from a file or by GitHub Actions, this is the author of the commit that first added the file, not the account that copied it. An issue that exists only as a closing commit gets the author of that commit.
- **Starred** shows only the issues you starred. Click **☆** to the left of an issue to star it, and again to remove the star. Stars are saved in the app, so everyone who uses this copy of the app sees the same ones.

Pick an issue on the left to read it. Each status has its own color. The details have three tabs:

- **Content** opens first: symptoms, cause, fix, checks and the other sections of the issue. A new feature has background, what to build and implementation instead of symptoms, cause and fix.
- **Linked commits** lists its commits. The code change of the latest commit that touched code opens by itself.
- **Linked issues** lists related issues. Click one to open it.

A commit belongs to an issue when its title contains the issue number, its message has an `Issue: ISS-<number>` line, or the issue lists its hash after `앞선 커밋` (earlier commits). You can also choose commits yourself: press **Choose commits** in **+ New issue**, **Understanding notes** or **Edit GitHub issue**, tick them in the list and press **Link**. Search looks through all branches. Commits chosen in **Understanding notes** are saved in this app only; the ones chosen when you create or edit a GitHub issue are written in the issue, so everyone sees them.

### Write down what you learned and sign off

Press **Understanding notes** on an issue.

<img src="images/understanding.webp" width="640" alt="Understanding notes for an issue, with a briefing above the form">

1. Press **AI briefing & question** for a briefing: the root cause, the fix, trade-offs, and a question to check yourself. The button appears only when the issue has linked commits.
2. Copy the parts you agree with using **Put in this field**, and correct them.
3. Press **Save** at the bottom.
4. When you understand the cause and the fix, press **Sign off**.

For a new feature, the fields are background and implementation instead of root cause and fix.

With an API key set under **AI keys** at the bottom of the sidebar, the briefing sends the commit's diff and your notes to the provider you chose: Gemini, OpenAI or Claude. The button shows which one is in use, for example **AI keys · Claude**. Without a key you get a simple draft made from the diff's line counts, as in the screenshot. The briefing is written in the language of the screen.

Notes are saved in the app. They never change the GitHub issue: GitHub is the source for the title, status and content.
For a connected local folder that already has an issue file for that issue in `docs/issues/`, the notes are also written to that file.

**+ New issue** at the top of the page records a new issue. Choose **Bug** or **New feature** first. A bug has symptoms, cause and fix; a new feature has background, what to build and implementation. Both have checks, remaining work and timeline. Only the title is required. Write a file name in backticks to link that file.

- **Create on GitHub** (GitHub repositories only) shows the number, labels, account and content first, and creates the GitHub issue when you confirm. For a bug, choose a severity before that. It needs a token with Issues write access, and the page must be open on the PC that runs the app. To change the issue later, press **Edit GitHub issue**. To change its kind, change the label on GitHub.
- **Save in this app only** keeps the record in the app. To fill in the rest later, press **Understanding notes** on the issue.

## 6. Check commits, files and pull requests

The other tabs on the work details page cover the rest.

### Issues by file (tab 2)

Files ranked by how many issues touched them, without Markdown files (`.md`). For each file, the app writes instructions for an AI coding agent: the file's past issues, their causes and fixes, and rules to follow. Copy them with **Copy safety instructions** and paste them in before you ask the agent to change that file.

![File list on the left, past issues and rules for the selected file on the right](images/workspace-hotspots.webp)

### Commits (tab 3)

Recent commits with their code changes. **Record as an issue** turns a commit into an issue.

![Commit list with the code change of the selected commit](images/workspace-commits.webp)

### Statistics (tab 4)

- **Left:** how often each file changed in the last 7, 14 or 30 days, or overall (**All**). Click a file to see its history on the right. Click a commit there and its diff opens right below it; click again to close it.
- **Files that change together (co-change)**, further down on the left: files that tend to change together.

Markdown files (`.md`) are left out of this tab.

![File change counts and files that change together](images/workspace-statistics.webp)

### Pull requests (tab 5)

Pull requests from GitHub with their description, reviews, commits and changed files. Click a commit to see only its changes; click it again or press **Show all changes** to go back to every changed file. Approve and merge on GitHub.

![Pull request list with the details and code changes of the selected one](images/workspace-pulls.webp)

## 7. Keep a research notebook

Open **Research notebook** at the top left to keep notes and experiments for the selected repository.

![Research notebook with cards for a question, a mind map, a paper and three experiments](images/research-notebook.webp)

**Personal** and **Team** at the top choose where records are kept:

| Choice | Where records are kept |
|---|---|
| **Personal** | In this browser only. Clearing the site data removes them. |
| **Team** | In the app. Anyone who can open the app can read, add, edit and delete them. Removing the repository from the app deletes them. |

**Copy to team** on a personal record makes a team copy, after you review it. The two are not kept in sync.

### Add a note

Press **+ New note**. It opens as **Free form**: a title and text. Pick another template to change the fields; what you already wrote stays. Text can use GitHub Markdown, such as headings, lists, task lists, tables and code; for a free-form note, **Preview** shows how it will look while you write.

| Template | Use it for |
|---|---|
| **Research question** | A question, a hypothesis and the plan. Records with the same question are grouped together. |
| **Paper** | A link, DOI or arXiv ID with your notes. **Extract PDF text** reads the text of a PDF; scanned pages are not read. |
| **Log experiment** | Conditions, results, dataset, code revision and what to try next |

Every record is a card. Click it to read the whole record in a window. A research question opens with its hypotheses, experiments, papers and conclusions.

Write results as `loss=0.41`, one per line. The card shows the last value, and draws a chart when the same name appears more than once.

Tick **Compare** on two or more experiments to see them side by side. **Record conclusion** then links the ones for the same question as evidence.

**All** shows only the latest records of each type. To see the rest, pick a type above the cards or press **Show all** next to its heading.

Use the search box and **Failures only** to narrow the records. **Edit** and **Delete** are on each card and in its window; for questions and conclusions, open the question. Deleting cannot be undone.

To delete records or copy them to the team several at a time, press **Select**, click the cards and use the bar at the bottom. For hypotheses, open the question and tick them. Deleting a question also deletes its hypotheses, background and conclusions. Deleting a hypothesis keeps its conclusions. Experiments, papers and reports are kept in both cases, unless you select them too.

### Draw a mind map or diagram

Press **+ New note**, then **Draw a mind map**.

![Drawing window with a model structure: shapes on the left, alignment tools above, arrows between the shapes](images/mind-map.webp)

- Click a shape on the left, or drag it into place. **Insert an example** adds a workflow or a model structure to start from.
- Double-click a shape or line to write on it. Click the **+** beside a shape to add the next one, or drag it onto another shape to connect them.
- Add an image from a file, by dropping it, or with Ctrl+V.
- With several shapes selected, use the alignment tools. **Auto layout** arranges everything along the arrows.
- **Guides** shows the grid and alignment lines. **Snap** lines shapes up while you drag. Both can be turned off.

| Do this | To |
|---|---|
| Drag on an empty spot | Select several shapes; hold Shift to add to the selection |
| Drag with the right mouse button | Move around the map |
| Ctrl + mouse wheel | Zoom |
| Alt + drag, Alt + arrow keys | Move in fine steps, without snapping |
| Ctrl + drag a shape | Copy it |
| Shift + drag a shape | Move only horizontally or vertically |
| Tab / Enter / F2 / Delete | Add the next one / add one beside it or write / edit the text / delete |
| Ctrl+Z / Ctrl+Y | Undo / redo |

Press **Save** (**Save to team** in team records) to keep the map in the notebook, and click its card to edit it again. Personal maps share the browser's storage, often about 5 MB, so a map with many images may not fit. If so, the window stays open and says so.

### Track a run

Open **Track a run** and download `vibe_run.py`. Put it before your usual command:

```bash
python vibe_run.py -- python train.py --lr 0.001
```

It records the command, code revision, time, exit code, packages, GPU and the measurements printed as `name=number`. The JSON file is saved in `vibe-runs` in your home folder. Load it with **Import a run**. Some keys and tokens are masked, but not all: check the command and log before you share them.

### Write a report

Choose **Today** or **Last 7 days** and press **Create report**. The draft lists your records and the recent commits. Edit it, then save it or download it as Markdown.

> **Send to AI for summary** sends the text in the box to the AI provider set under **AI keys**. Nothing is sent until you press it.

## 8. Troubleshooting

| Problem | What to do |
|---|---|
| New commits don't show up | Wait for the next sync (every 5 minutes), then press **Refresh** in the sidebar. That button only reloads what is already synced. To sync now, press **Sync now** at the top of the sidebar. |
| A repository shows **Error** | Open it on the work details page to read the message, fix the branch or token, and press **Sync again**. |
| An issue made on another branch doesn't show up | Check that the issue is on GitHub with the `이슈 기록` label and an `[ISS-<number>]` title, and that the token has read access to Issues. If GitHub can't be read, the sidebar says why and the app shows what it last read. |
| Pull requests can't be read | Check that the token saved under **Token** in the sidebar has read access to Pull requests. Only GitHub repositories are supported. |
| An issue is missing from the feature map | The `기능:` line at the top of the issue must match the feature docs exactly, as `Area / Feature`. |
| Personal research notes are gone | They are kept only in the browser you wrote them in, for that address. Open the app in the same browser at the same address. If the site data was cleared, they cannot be recovered. |
| Another PC can't connect | Start the app with `--port` (for example `--port 9000`) and without `--local`. Otherwise it is open on this PC only. The address is printed in the terminal when it starts, and so is the password if one was set with `--pw`. |
