# Browser walkthroughs

They drive a real Banco in Chromium, next to the one you use: port 8799, home in `/tmp`.

```sh
python3 -m venv /tmp/pw && /tmp/pw/bin/pip install playwright && /tmp/pw/bin/playwright install chromium
PLAYWRIGHT_PYTHON=/tmp/pw/bin/python e2e/run.sh menus method
```

`run.sh` starts the scripted models (:1298 for `ide.py`, :1299 for `method.py`) and gives each script a clean Banco through `reset.sh`. Logs and pictures go to `E2E_OUT`, or to `/tmp/banco-e2e-out`. It exits with 1 when a script fails.

The models are scripted: the Claude Code CLI is the real one, the answers are not. `ide.py`, `compose.py`, `tools2.py` and `pictures.py` need Docker, `tools2.py` needs Node too, and every script needs the `.venv` that `./banco` creates at its first start. `ide.py` uses a simulated `kubectl`. Shortcuts are written `ControlOrMeta+…`: the editor listens to ⌘ on a Mac and to Ctrl elsewhere.

`pictures.py` is not a test: it photographs every window in both themes and measures it with axe. It needs the path of `axe.min.js` in `AXE`, and writes `measures.json` next to the pictures. `focus.py` checks that keys and unsent text do not get lost, `keys.py` that the shortcuts on screen exist on the keyboard of the reader, `logout.py` that leaving in one window closes the others, `margin.py` the menu of the left margin, `looks.py` the contrasts, the field of the messages, the wide conversation, the room for a finger and the errors of a dialog, `chat.py` the shape and the edges of the conversation, `talk.py` how a conversation reads at seven widths, in both themes and under a finger (it measures with axe too when `AXE` is set, and says so when it is not), `tree.py` the tree of the tasks, `side.py` two files side by side, `conflicts.py` a merge with conflicts, from the band to the commit, `gitwindow.py` the window of git, from the branches to one file of a commit, `frame.py` what is around the code: the row above, the strip of windows, the head and the box of the conversation, `widths.py` every window at eight widths: no text cut, no command out of the screen, what is chosen stands out, `model.py` the choice of the model, `handoff.py` the text that another connection receives, `login.py` the page to sign in (`E2E_URL` sends it to another address), `backlog.py` the board: its columns, the search, two copies of an epic, every width in both themes (`AXE` as above; `E2E_URL` and `E2E_SAMPLE` send it to another Banco and to another copy of the sample), `card.py` a card of the board, opened: its text, its column, its comments, and what is written there and not yet saved. `linecard.py` the card of an item of a specification: its line in `tasks.md`, the evidence, the agent, and a card whose line is gone. The three share `board.py`.
