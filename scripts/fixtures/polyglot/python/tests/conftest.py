import os
import pathlib


def mark_ran(name: str) -> None:
    pathlib.Path(os.environ["TEST_RESULTS_DIR"], name).write_text("ran\n")
