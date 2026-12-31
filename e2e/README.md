# Browser walkthroughs

They drive a real Banco in Chromium, next to the one you use: port 8799, home in `/tmp`.

```sh
python3 -m venv /tmp/pw && /tmp/pw/bin/pip install playwright && /tmp/pw/bin/playwright install chromium
PLAYWRIGHT_PYTHON=/tmp/pw/bin/python e2e/run.sh menus method
```

`run.sh` starts the scripted models (:1298 for `ide.py`, :1299 for `method.py`) and gives each script a clean Banco through `reset.sh`. Logs and pictures go to `E2E_OUT`, or to `/tmp/banco-e2e-out`. It exits with 1 when a script fails.

`start.py` starts a project that lacks its packages, in nine kinds of folder, reads what the dialog says, and runs it in a real container of `python:3.13-slim`. It needs Docker.

`restore.py` takes back one change of a long file, also when every line is there twice, times a key in it, and reads where a search stopped. It reads `E2E_URL` too, and measures with axe when `AXE` is set, as `database.py` does.

The models are scripted: the Claude Code CLI is the real one, the answers are not. `ide.py`, `compose.py`, `tools2.py` and `pictures.py` need Docker, `tools2.py` needs Node too, and every script needs the `.venv` that `./banco` creates at its first start. `ide.py` uses a simulated `kubectl`. Shortcuts are written `ControlOrMeta+…`: the editor listens to ⌘ on a Mac and to Ctrl elsewhere.

`pictures.py` is not a test: it photographs every window in both themes and measures it with axe. It needs the path of `axe.min.js` in `AXE`, and writes `measures.json` next to the pictures. It also fails when two different requests of an agent look the same, or when a part of one is hidden. `PARTS` chooses some of its parts: `PARTS=warnings`, or `PARTS="agent windows"`. `versions.py` checks whose the two sides of a conflict are, in everything that git can stop halfway. `backlog.py` writes, searches, corrects, moves and deletes an item of the board, and measures it at every width, `move.py` moves its cards with the mouse, the menu and the keyboard; `board.py` is what it stands on, not a walkthrough. `editor.py` checks that nothing written in a file gets lost and that the page shows what is on the disk, `focus.py` checks that keys and unsent text do not get lost, `keys.py` that the shortcuts on screen exist on the keyboard of the reader, `logout.py` that leaving in one window closes the others, `margin.py` the menu of the left margin, `looks.py` the contrasts, the field of the messages, the wide conversation, the room for a finger and the errors of a dialog, `chat.py` the shape and the edges of the conversation, `talk.py` how a conversation reads at seven widths, in both themes and under a finger (it measures with axe too when `AXE` is set, and says so when it is not), `tree.py` the tree of the tasks, `side.py` two files side by side, `conflicts.py` a merge with conflicts, from the band to the commit, `gitwindow.py` the window of git, from the branches to one file of a commit, `frame.py` what is around the code: the row above, the strip of windows, the head and the box of the conversation, `widths.py` every window at eight widths: no text cut, no command out of the screen, what is chosen stands out, and the menus in the window also with the text spaced out as WCAG 1.4.12 asks, `model.py` the choice of the model, `handoff.py` the text that another connection receives, `database.py` that the window of the databases loses neither a long value nor a change that waits (`E2E_URL` and `E2E_OUT` too), `login.py` the page to sign in (`E2E_URL` sends it to another address).
