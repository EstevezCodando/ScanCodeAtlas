# Contribuições e comunicação de alterações

Autor e mantenedor: **J. Estevez Alvarez**.

Antes de usar uma versão modificada, abra uma
[issue de aviso](https://github.com/EstevezCodando/ScanCodeAtlas/issues/new?template=modification_notice.yml)
com versão de origem, arquivos alterados, data, resumo e finalidade. Não inclua
credenciais, dados pessoais ou código confidencial. Este aviso não autoriza
redistribuição, publicação de patches ou uso comercial; esses usos dependem de
autorização escrita, conforme [LICENSE](LICENSE).

Para propor uma contribuição ao projeto oficial, primeiro descreva a proposta
em uma issue e combine a autorização para envio do código. A contribuição não
transfere automaticamente direitos autorais. Termos de incorporação devem ser
acordados por escrito com o mantenedor.

## Verificações locais

Prepare o ambiente com o [uv](https://docs.astral.sh/uv/getting-started/installation/):

```powershell
uv sync --extra dev
.venv\Scripts\Activate.ps1
```

Em Linux/macOS, ative com `source .venv/bin/activate`. Com o ambiente ativo:

```console
ruff check src tests
ruff format --check src tests
mypy
pytest
codeatlas analyze . --no-serve --no-open
python -m build
```

Não inclua `.codeatlas/`, ambientes virtuais, bancos, caches, credenciais ou
configuração MCP da sua máquina na distribuição. Consulte [docs/ARQUITETURA.md](docs/ARQUITETURA.md).
