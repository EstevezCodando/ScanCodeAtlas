"""Saída no terminal, compartilhada pelos comandos."""

from rich.console import Console

console = Console(highlight=False)
err_console = Console(stderr=True, style="bold red", highlight=False)
