"""Общий доступ к журналам модулей из менеджеров Celery и Beat."""

import logging
from typing import Mapping, Protocol


class _LoggerConfig(Protocol):
    def get_module_loggers(self) -> dict[str, logging.Logger]: ...


class ModuleLoggersMixin:
    modules_configs: Mapping[str, _LoggerConfig]

    def get_module_loggers(self) -> dict[str, dict[str, logging.Logger]]:
        return {name: config.get_module_loggers() for name, config in self.modules_configs.items()}
