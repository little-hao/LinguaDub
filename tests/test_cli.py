import pytest
import typer

from linguadub.cli import _cancellable
from linguadub.process import ProcessCancelled


def test_cancellation_has_clean_cli_exit() -> None:
    def cancelled() -> None:
        raise ProcessCancelled("test cancellation")

    with pytest.raises(typer.Exit) as exc_info:
        _cancellable(cancelled)
    assert exc_info.value.exit_code == 130
