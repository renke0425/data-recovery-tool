"""Start Lifeline: `python -m lifeline` opens the app, `python -m lifeline scan ...` runs the CLI."""
import multiprocessing
import sys


def main():
    multiprocessing.freeze_support()  # scan workers re-enter here in frozen builds
    if len(sys.argv) > 1 and sys.argv[1] in ("list", "scan", "load", "partitions", "trash", "image",
                                             "-h", "--help", "--version"):
        from lifeline.cli import main as cli
        sys.exit(cli())
    # 把 Qt 的致命消息（qFatal / qWarning）落到文件，崩了也能看到原因
    import datetime, os
    from PyQt6.QtCore import qInstallMessageHandler
    log_path = os.path.join(os.path.expanduser("~"), "lifeline_crash.log")
    def _qt_log(mode, ctx, msg):
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write("%s [%s] %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), mode, msg))
                f.flush()
        except Exception:
            pass
    qInstallMessageHandler(_qt_log)
    from lifeline.ui.main_window import run
    run()


if __name__ == "__main__":
    main()
