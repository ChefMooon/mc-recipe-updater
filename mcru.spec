# Windows one-file CLI and TUI executables from the existing entry points.
resources = [('mcru_resources/mapping-presets.json', 'mcru_resources'), ('tui/assets/mcru.asciimtn', 'tui/assets')]
cli = Analysis(['cli.py'], datas=resources)
tui = Analysis(['tui/main.py'], datas=resources)
cli_exe = EXE(PYZ(cli.pure), cli.scripts, cli.binaries, cli.datas, name='mcru', console=True)
tui_exe = EXE(PYZ(tui.pure), tui.scripts, tui.binaries, tui.datas, name='mcru-tui', console=True)
