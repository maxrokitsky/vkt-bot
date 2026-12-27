"""Точки входа ``vkt_bot.main``."""

from __future__ import annotations

import asyncio
import json
import signal
from typing import TYPE_CHECKING, Any

import pytest
from watchfiles import Change, PythonFilter

from vkt_bot import main as main_module

if TYPE_CHECKING:
    import pathlib


@pytest.fixture(autouse=True)
def no_app_build(monkeypatch: pytest.MonkeyPatch, app: Any) -> None:  # noqa: ANN401
    """Не пересобирать приложение в каждом тесте."""
    monkeypatch.setattr(main_module, "create_app", lambda: app)


class TestMainCoroutine:
    """``main``."""

    async def test_runs_dispatcher(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        async def run() -> None:
            calls.append("run")

        monkeypatch.setattr(main_module.dispatcher, "run", run)
        await main_module.main()

        assert calls == ["run"]

    async def test_cancellation_is_handled(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        async def run() -> None:
            raise asyncio.CancelledError

        monkeypatch.setattr(main_module.dispatcher, "run", run)

        with caplog.at_level("INFO", logger="vkt_bot"):
            await main_module.main()

        assert "bot.stopped" in caplog.text

    async def test_other_errors_propagate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def run() -> None:
            msg = "боом"
            raise RuntimeError(msg)

        monkeypatch.setattr(main_module.dispatcher, "run", run)

        with pytest.raises(RuntimeError, match="боом"):
            await main_module.main()

    async def test_sigterm_cancels_main(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        started = asyncio.Event()

        async def run() -> None:
            started.set()
            await asyncio.Future()

        monkeypatch.setattr(main_module.dispatcher, "run", run)

        with caplog.at_level("INFO", logger="vkt_bot"):
            task = asyncio.create_task(main_module.main())
            await started.wait()
            signal.raise_signal(signal.SIGTERM)
            await task

        assert "bot.stopped" in caplog.text


class TestStartBot:
    """``start_bot``."""

    def test_checks_settings_builds_app_and_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []

        monkeypatch.setattr(
            main_module, "check_settings", lambda: calls.append("check")
        )
        monkeypatch.setattr(
            main_module, "create_app", lambda: calls.append("app") or None
        )
        monkeypatch.setattr(
            main_module.asyncio, "run", lambda coro: calls.append("run") or coro.close()
        )

        main_module.start_bot(argv=[])

        assert calls == ["check", "app", "run"]

    def test_reload_runs_watchfiles_on_default_dirs(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        captured: dict[str, Any] = {}

        def fake_run_process(*paths: str, **kwargs: Any) -> int:  # noqa: ANN401
            captured["paths"] = paths
            captured.update(kwargs)
            return 0

        monkeypatch.setattr(main_module, "check_settings", lambda: None)
        monkeypatch.setattr(main_module, "init_logging", lambda: None)
        monkeypatch.setattr(main_module, "run_process", fake_run_process)

        with caplog.at_level("INFO", logger="vkt_bot"):
            main_module.start_bot(argv=["--reload"])
            captured["callback"]({(Change.modified, "src/vkt_bot/main.py")})

        assert captured["paths"] == main_module.RELOAD_DIRS
        assert captured["target"] is main_module._run_bot
        assert isinstance(captured["watch_filter"], PythonFilter)
        assert "bot.reload_enabled" in caplog.text
        assert "bot.reloading" in caplog.text

    def test_reload_accepts_custom_dirs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        def fake_run_process(*paths: str, **kwargs: Any) -> int:  # noqa: ANN401
            captured["paths"] = paths
            return 0

        monkeypatch.setattr(main_module, "check_settings", lambda: None)
        monkeypatch.setattr(main_module, "init_logging", lambda: None)
        monkeypatch.setattr(main_module, "run_process", fake_run_process)

        main_module.start_bot(
            argv=[
                "--reload",
                "--reload-dir",
                "/app/src",
                "--reload-dir",
                "/app/plugins",
            ]
        )

        assert captured["paths"] == ("/app/src", "/app/plugins")


class TestStartServer:
    """``start_server``."""

    def test_runs_uvicorn_on_expected_address(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def run(target: str, **kwargs: Any) -> None:  # noqa: ANN401
            captured["target"] = target
            captured.update(kwargs)

        monkeypatch.setattr(main_module, "check_settings", lambda: None)
        monkeypatch.setattr(main_module.uvicorn, "run", run)

        main_module.start_server()

        assert captured["target"] == "vkt_bot.webapp.app:create_app"
        assert captured["host"] == "0.0.0.0"  # noqa: S104
        assert captured["port"] == 8765
        assert captured["reload_dirs"] == list(main_module.RELOAD_DIRS)


class TestExportSchema:
    """``export_schema``."""

    def test_writes_openapi_json(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: pathlib.Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr(main_module, "check_settings", lambda: None)
        monkeypatch.chdir(tmp_path)

        main_module.export_schema()

        schema = json.loads((tmp_path / "openapi.json").read_text())
        assert schema["info"]["title"] == "VKT Bot API"
        assert "openapi.json exported" in capsys.readouterr().out


class TestShell:
    """``shell``."""

    def test_starts_ipython_with_session(
        self, monkeypatch: pytest.MonkeyPatch, session_factory: Any
    ) -> None:
        captured: dict[str, Any] = {}

        def start_ipython(argv: list[str], user_ns: dict[str, Any]) -> None:  # noqa: ARG001
            captured["user_ns"] = user_ns

        monkeypatch.setattr(main_module, "check_settings", lambda: None)
        monkeypatch.setattr(main_module.IPython, "start_ipython", start_ipython)
        monkeypatch.setattr(main_module.asyncio, "run", lambda coro: coro.close())

        main_module.shell()

        assert "session" in captured["user_ns"]

    def test_builds_the_app_without_the_web(self) -> None:
        """IPython поднимает ``bootstrap``, а не ``create_app``.

        Логи, модели и плагины в оболочке нужны, FastAPI — нет.
        """
        names = main_module.shell.__code__.co_names

        assert "bootstrap" in names
        assert "create_app" not in names


class TestCheckSettings:
    """``check_settings`` при валидных настройках."""

    def test_does_not_exit(self) -> None:
        main_module.check_settings()
