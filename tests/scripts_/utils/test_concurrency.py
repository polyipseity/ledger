"""Tests for :mod:`scripts.utils.concurrency`.

Verify that :func:`scripts.utils.concurrency.gather_and_raise` aggregates
exceptions raised by concurrent tasks into a :class:`BaseExceptionGroup` and
returns normally when all tasks succeed.
"""

from subprocess import CalledProcessError

import anyio.lowlevel
import pytest
from anyio import get_cancelled_exc_class

from scripts.utils import concurrency

"""Public symbols exported by this module (none)."""
__all__ = ()


async def _ok_x(x: int) -> int:
    """A trivial coroutine that returns the given integer."""
    await anyio.lowlevel.checkpoint()
    return x


async def _err_msg(msg: str) -> None:
    """A trivial coroutine that raises a RuntimeError."""
    await anyio.lowlevel.checkpoint()
    raise RuntimeError(msg)


async def _err_called_process(stderr: str) -> None:
    """Raise a :class:`CalledProcessError` after yielding control once."""
    await anyio.lowlevel.checkpoint()
    raise CalledProcessError(2, ["hledger", "check"], output="", stderr=stderr)


@pytest.mark.anyio
async def test_gather_and_raise_no_error() -> None:
    """When all tasks succeed, gather_and_raise should return normally."""
    await concurrency.gather_and_raise(_ok_x(1), _ok_x(2))


@pytest.mark.anyio
async def test_gather_and_raise_with_errors() -> None:
    """When tasks raise, a BaseExceptionGroup is raised containing them."""
    with pytest.raises(BaseExceptionGroup) as exc:
        await concurrency.gather_and_raise(_err_msg("a"), _err_msg("b"), _ok_x(1))
    # The group should contain the two runtime errors
    assert any(isinstance(e, RuntimeError) for e in exc.value.exceptions)


@pytest.mark.anyio
async def test_gather_and_raise_includes_called_process_details() -> None:
    """CalledProcessError summaries should include stderr details in group message."""
    with pytest.raises(BaseExceptionGroup) as exc:
        await concurrency.gather_and_raise(_err_called_process("parse failure"))

    msg = str(exc.value)
    assert "Command ['hledger', 'check'] failed with exit code 2." in msg
    assert "stderr: parse failure" in msg


@pytest.mark.anyio
async def test_a_setup_error_of_any_type_joins_the_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An error outside the awaited callables is reported, not escaped."""

    class _Broken:
        """A task group whose entry raises instead of yielding a group."""

        async def __aenter__(self) -> None:
            """Raise instead of yielding a task group."""
            raise OSError("no task group today")

        async def __aexit__(self, *_exc: object) -> None:
            """Never reached, because the entry already raised."""

    monkeypatch.setattr(concurrency, "create_task_group", lambda: _Broken())

    pending = _ok_x(1)
    with pytest.raises(BaseExceptionGroup) as caught:
        await concurrency.gather_and_raise(pending)
    # The setup error stopped the awaitable from ever being scheduled.
    pending.close()

    assert any(isinstance(item, OSError) for item in caught.value.exceptions)


@pytest.mark.anyio
async def test_cancellation_propagates_instead_of_joining_the_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cancelled scope must end the caller, not be reported as a failure."""

    class _Cancelled:
        """A task group whose entry raises the backend's cancellation error."""

        async def __aenter__(self) -> None:
            """Raise instead of yielding a task group."""
            raise get_cancelled_exc_class()("scope cancelled")

        async def __aexit__(self, *_exc: object) -> None:
            """Never reached, because the entry already raised."""

    monkeypatch.setattr(concurrency, "create_task_group", lambda: _Cancelled())

    pending = _ok_x(1)
    with pytest.raises(get_cancelled_exc_class()):
        await concurrency.gather_and_raise(pending)
    # The cancellation stopped the awaitable from ever being scheduled.
    pending.close()
