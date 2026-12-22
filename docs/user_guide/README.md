# User guide sources

`../user_guide.pdf` is built from the Markdown chapters in `chapters/` (in file-name order) with `style.css`:

```bash
/opt/anaconda3/bin/python3 docs/user_guide/make_figures.py      # modem/channel figures -> img/
/opt/anaconda3/bin/python3 docs/user_guide/build_guide.py       # -> docs/user_guide.pdf (headless Google Chrome)
```

Other figures:
- `img/fec/` comes from `host/tools/fec_explorer.py` (commands in chapter 9).
- `img/gui_*.png` are GUI screenshots: `/opt/anaconda3/bin/python3 docs/user_guide/make_screenshots.py` (simulator, about
  a minute).
