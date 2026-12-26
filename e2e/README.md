# Browser walkthroughs

They drive a real Banco in Chromium, next to the one you use: port 8799, home in `/tmp`.

```sh
pip install playwright && playwright install chromium
python3 e2e/scripted_claude.py &   # scripted model on :1298, for ide.py
python3 e2e/scripted_plan.py &     # scripted model on :1299, for method.py
e2e/reset.sh && python3 e2e/menus.py
```

Run `reset.sh` before each script. The models are scripted: the Claude Code CLI is the real one, the answers are not. `compose.py` needs Docker and the image of the sample project, `tools2.py` needs Node.
