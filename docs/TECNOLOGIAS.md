# Tecnologias e limites

| Componente | Tecnologia real |
| --- | --- |
| Runtime | Python 3.12+ |
| Instalação | uv |
| CLI | Typer e Rich |
| Modelos | Pydantic v2 |
| Persistência | SQLite, biblioteca padrão |
| Algoritmos e comunidades | NetworkX |
| Parser Python | `ast`, biblioteca padrão |
| Parser Java | Expressões regulares e heurísticas |
| Notas | Markdown e PyYAML |
| Busca básica | BM25 implementado localmente |
| Embeddings opcionais | ChromaDB, extra `semantic` |
| API | FastAPI e Uvicorn |
| Agentes | MCP (JSON-RPC por stdin/stdout), implementação própria |
| Interface | HTML/JavaScript, Sigma.js e Graphology |
| Distribuição | Hatchling, wheel e sdist |
| Verificação | pytest, pytest-cov, Ruff e mypy |

Os intervalos de dependência estão em `pyproject.toml`. Esta distribuição não usa
Next.js, React, Tree-Sitter ou ArangoDB como componentes implementados.

## Interpretação das métricas

O índice de tokens compara o texto do fonte à representação resumida de símbolos;
usa `ceil(caracteres / 4)`. Não mede tokens faturados, qualidade de respostas ou
tempo economizado. Pacotes menores podem omitir informação necessária.

AI Readiness combina tipagem, documentação, tamanho, grau e testes. O fator de testes é
a fração das funções públicas de produção chamadas por algum teste (arestas `TESTS`);
sem nenhuma ligação, vale zero. É vínculo estático, não cobertura: a cobertura executada
é medida separadamente por pytest-cov.

Tech-Debt pondera issues por severidade, conexões e indícios de exposição de API.
Contagens e scores variam com formatação, filtros, linguagens e precisão do grafo.
Compare relatórios com cautela e confirme alertas no código antes de agir.

O JavaScript externo é cacheado localmente no primeiro uso. Dependências e modelos
mantêm seus próprios termos, documentados em [NOTICE.md](../NOTICE.md).
