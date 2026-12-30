"""
Exportador de documentação viva para o Code Atlas.

Gera ARCHITECTURE.md — documentação navegável que:
  - Descreve a arquitetura em camadas do projeto
  - Lista todos os endpoints REST com suas cadeias completas
  - Documenta cada classe com seus relacionamentos
  - Fornece guia de contexto para agentes de IA
  - Usa links Markdown [[Wikilink]] compatíveis com Obsidian
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from codeatlas.core.models import EdgeType, Graph, Node, NodeType

# ---------------------------------------------------------------------------
# Module-level helpers for _section_layers
# ---------------------------------------------------------------------------


def _layer_names(layers: dict, layer_key: str, max_items: int = 6) -> str:
    """Formata nomes de nós de uma camada em string legível com contador de excedentes."""
    nodes = layers[layer_key]
    if not nodes:
        return ""
    names = ", ".join(f"**{n.label}**" for n in nodes[:max_items])
    if len(nodes) > max_items:
        names += f" (+{len(nodes) - max_items} mais)"
    return names


def _render_arch_diagram(layers: dict) -> list:
    """Gera as linhas do diagrama ASCII de arquitetura para Spring Boot e FastAPI."""
    arch_lines: list = []
    has_spring = any(layers[k] for k in ("controller", "service", "repository", "entity", "lombok"))
    has_fastapi = any(layers[k] for k in ("router", "model", "schema"))

    if has_spring:
        if layers["controller"]:
            arch_lines.append(f"```\n{_layer_names(layers, 'controller')}  (@RestController)\n")
        if layers["service"]:
            arch_lines.append(f"    down CALLS\n{_layer_names(layers, 'service')}  (@Service)\n")
        if layers["repository"]:
            arch_lines.append(
                f"    down CALLS\n{_layer_names(layers, 'repository')}  (@Repository)\n"
            )
        if layers["entity"]:
            arch_lines.append(f"    down USES\n{_layer_names(layers, 'entity')}  (Model/Entity)\n")
        if layers["lombok"]:
            arch_lines.append(f"\nDTOs: {_layer_names(layers, 'lombok')}\n")

    if has_fastapi:
        if layers["router"]:
            arch_lines.append(f"```\n[Routers]\n{_layer_names(layers, 'router')}\n")
        if layers["service"]:
            arch_lines.append(f"    down CALLS\n[Services]\n{_layer_names(layers, 'service')}\n")
        if layers["model"]:
            arch_lines.append(f"    down USES\n[Models/ORM]\n{_layer_names(layers, 'model')}\n")
        if layers["schema"]:
            arch_lines.append(f"\n[Schemas/DTOs]: {_layer_names(layers, 'schema')}\n")

    arch_lines.append("```\n")
    return arch_lines


def _render_layers_table(graph: "Graph", dep_edges: list) -> list:
    """Gera linhas Markdown da tabela de dependências entre classes."""
    if not dep_edges:
        return []
    rows: list = [
        "### Dependências entre Classes\n",
        "| Classe | Depende de | Campo |\n",
        "|--------|-----------|-------|\n",
    ]
    for edge in dep_edges:
        src = graph.get_node(edge.source_id)
        tgt = graph.get_node(edge.target_id)
        if src and tgt:
            field = edge.metadata.get("field_name", "")
            rows.append(f"| {src.label} | {tgt.label} | `{field}` |\n")
    rows.append("\n")
    return rows


class DocsExporter:
    """Gera documentação Markdown navegável a partir do grafo."""

    def export(self, graph: Graph, output_path: Path) -> None:
        """Gera ARCHITECTURE.md no output_path."""
        md = self._build_markdown(graph)
        output_path.write_text(md, encoding="utf-8")

    def export_context_json(self, graph: Graph, output_path: Path) -> None:
        """Gera context.json — mapa estruturado para consumo por IA."""
        import json

        ctx = self._build_context(graph)
        output_path.write_text(json.dumps(ctx, indent=2, ensure_ascii=False), encoding="utf-8")

    # ── Markdown ──────────────────────────────────────────────────────────────

    def _build_markdown(self, graph: Graph) -> str:
        parts: list[str] = []
        s = graph.stats

        # Cabeçalho
        parts.append(f"# {graph.name} — Documentação do Sistema\n")
        parts.append(
            f"> Gerado automaticamente pelo **Code Atlas** em "
            f"{datetime.now().strftime('%Y-%m-%d %H:%M')}  \n"
            f"> {s['total_nodes']} nós · {s['total_edges']} arestas · "
            f"[Abrir no Visualizador](http://localhost:3002) · "
            f"[Docs API](http://localhost:3002/api/docs)\n"
        )

        # Visão geral
        parts.append(self._section_overview(graph))

        # Camadas da arquitetura
        parts.append(self._section_layers(graph))

        # Endpoints REST
        endpoints = graph.nodes_by_type(NodeType.ENDPOINT)
        if endpoints:
            parts.append(self._section_endpoints(graph, endpoints))

        # Classes detalhadas
        classes = graph.nodes_by_type(NodeType.CLASS) + graph.nodes_by_type(NodeType.CONTRACT)
        if classes:
            parts.append(self._section_classes(graph, classes))

        # Guia para IA
        parts.append(self._section_ai_guide(graph))

        return "\n".join(parts)

    def _section_overview(self, graph: Graph) -> str:
        s = graph.stats
        by_type = s.get("nodes_by_type", {})
        lines = ["## Visão Geral\n"]

        # Contagens relevantes
        counts = []
        for t, label in [
            ("file", "arquivos"),
            ("class", "classes"),
            ("endpoint", "endpoints REST"),
            ("method", "métodos"),
            ("variable", "campos"),
        ]:
            c = by_type.get(t, 0)
            if c:
                counts.append(f"**{c}** {label}")
        if counts:
            lines.append("**Resumo:** " + " · ".join(counts) + "\n")

        # Tecnologias detectadas (por tags)
        techs: set[str] = set()
        for node in graph.nodes.values():
            for tag in node.tags:
                if tag in ("controller", "service", "repository", "entity"):
                    techs.add("Spring Boot")
                if tag == "lombok":
                    techs.add("Lombok")
                if tag == "rest":
                    techs.add("REST API")
        if techs:
            lines.append("**Tecnologias detectadas:** " + ", ".join(sorted(techs)) + "\n")

        return "\n".join(lines) + "\n"

    def _section_layers(self, graph: Graph) -> str:
        """Gera a seção 'Arquitetura em Camadas' com diagrama e tabela de dependências."""
        lines = ["## Arquitetura em Camadas\n"]

        # Agrupa classes por camada — suporta Spring Boot (tags) e FastAPI (path convention)
        layers: dict[str, list[Node]] = {
            "controller": [],
            "service": [],
            "repository": [],
            "entity": [],
            "lombok": [],
            "router": [],
            "model": [],
            "schema": [],
        }

        all_classes = graph.nodes_by_type(NodeType.CLASS) + graph.nodes_by_type(NodeType.CONTRACT)
        for cls in all_classes:
            placed = False
            for layer in ("controller", "service", "repository", "entity"):
                if layer in cls.tags:
                    layers[layer].append(cls)
                    placed = True
                    break
            if not placed and "lombok" in cls.tags:
                layers["lombok"].append(cls)
                placed = True
            if not placed:
                fp = (cls.file_path or "").replace("\\", "/")
                if "/routers/" in fp:
                    layers["router"].append(cls)
                    placed = True
                elif "/services/" in fp or "/service" in fp:
                    layers["service"].append(cls)
                    placed = True
                elif "/models/" in fp and "schema" not in fp:
                    layers["model"].append(cls)
                    placed = True
                elif "/schemas/" in fp or "/schema" in fp:
                    layers["schema"].append(cls)
                    placed = True

        arch_lines = _render_arch_diagram(layers)
        if len(arch_lines) > 1:
            lines.extend(arch_lines)

        dep_edges = [e for e in graph.edges if e.type == EdgeType.DEPENDS_ON]
        lines.extend(_render_layers_table(graph, dep_edges))

        return "\n".join(lines) + "\n"

    def _section_endpoints(self, graph: Graph, endpoints: list[Node]) -> str:
        lines = ["## Endpoints REST\n"]

        # Tabela resumo — colunas genéricas (funciona para Java e Python)
        lines.append("| Método | Path | Implementação | Chama |\n")
        lines.append("|--------|------|---------------|-------|\n")

        def _ep_sort_key(n: Node) -> tuple:
            full = n.metadata.get("full_path") or n.metadata.get("path", "") or n.label
            http = n.metadata.get("http_method", "")
            return (full, http)

        for ep in sorted(endpoints, key=_ep_sort_key):
            http = ep.metadata.get("http_method", "")
            # Usa full_path (com prefixo do router) se disponível
            path = ep.metadata.get("full_path") or ep.metadata.get("path", "") or ep.label
            if not path.startswith("/") and " " in path:
                # Já é "METHOD /path" formato label
                parts = path.split(" ", 1)
                http = http or parts[0]
                path = parts[1] if len(parts) > 1 else path

            impl_method = self._find_endpoint_method(graph, ep)
            impl_str = ""
            service_calls: list[str] = []

            if impl_method:
                impl_str = f"`{impl_method.label}()`"
                for edge in graph.edges_from(impl_method.id):
                    if edge.type == EdgeType.CALLS:
                        called = graph.get_node(edge.target_id)
                        if called:
                            via = edge.metadata.get("via", called.label)
                            service_calls.append(f"`{via}`")

            svc_str = ", ".join(service_calls[:3]) or "—"
            lines.append(f"| **{http}** | `{path}` | {impl_str} | {svc_str} |\n")

        lines.append("\n")

        # Detalhes por endpoint
        lines.append("### Detalhes de Cada Endpoint\n")
        for ep in sorted(endpoints, key=_ep_sort_key):
            http = ep.metadata.get("http_method", "")
            path = ep.metadata.get("full_path") or ep.metadata.get("path", "") or ep.label
            if not path.startswith("/") and " " in path:
                parts = path.split(" ", 1)
                http = http or parts[0]
                path = parts[1] if len(parts) > 1 else path

            lines.append(f"#### `{http} {path}`\n")

            impl_method = self._find_endpoint_method(graph, ep)
            if impl_method:
                sig = impl_method.signature or impl_method.label + "()"
                lines.append(f"- **Implementação:** `{sig}`\n")
                lines.append(f"- **Arquivo:** `{impl_method.file_path}:{impl_method.line_start}`\n")

                # Cadeia de CALLS recursiva (1 nível de profundidade)
                call_edges = [
                    e for e in graph.edges_from(impl_method.id) if e.type == EdgeType.CALLS
                ]
                if call_edges:
                    lines.append("- **Cadeia de chamadas:**\n")
                    for edge in call_edges:
                        called = graph.get_node(edge.target_id)
                        if called:
                            via = edge.metadata.get("via", "")
                            called_file = (called.file_path or "").split("/")[-1]
                            sub_sig = called.signature or called.label
                            lines.append(
                                f"  - `{impl_method.label}()` → "
                                f"`{sub_sig}` "
                                f"({called_file}:{called.line_start})\n"
                            )
            lines.append("\n")

        return "\n".join(lines) + "\n"

    def _section_classes(self, graph: Graph, classes: list[Node]) -> str:
        lines = ["## Classes\n"]

        for cls in sorted(classes, key=lambda n: n.label):
            tags_str = ", ".join(f"`{t}`" for t in cls.tags) if cls.tags else "—"
            decorators_str = " ".join(f"`@{d}`" for d in (cls.metadata.get("decorators") or []))
            file_short = (cls.file_path or "").split("/")[-1]

            lines.append(f"### {cls.label}\n")
            lines.append(f"- **Arquivo:** `{file_short}` (linha {cls.line_start})\n")
            if decorators_str:
                lines.append(f"- **Anotações:** {decorators_str}\n")
            lines.append(f"- **Tags:** {tags_str}\n")

            # Campos
            fields = self._children_of(graph, cls, NodeType.VARIABLE)
            if fields:
                field_list = ", ".join(
                    f"`{f.label}: {f.metadata.get('field_type', '?')}`" for f in fields[:6]
                )
                lines.append(f"- **Campos:** {field_list}\n")

            # Métodos
            methods = self._children_of(graph, cls, NodeType.METHOD)
            if methods:
                m_list = ", ".join(f"`{m.label}()`" for m in methods[:8])
                lines.append(f"- **Métodos:** {m_list}\n")

            # Depende de
            dep_edges = [e for e in graph.edges_from(cls.id) if e.type == EdgeType.DEPENDS_ON]
            if dep_edges:
                deps = []
                for e in dep_edges:
                    tgt = graph.get_node(e.target_id)
                    if tgt:
                        deps.append(tgt.label)
                lines.append(f"- **Depende de:** {', '.join(deps)}\n")

            # Endpoints expostos
            ep_edges = [
                e
                for e in graph.edges_from(cls.id)
                if graph.get_node(e.target_id)
                and graph.get_node(e.target_id).type == NodeType.ENDPOINT  # type: ignore[union-attr]
            ]
            if ep_edges:
                eps = []
                for e in ep_edges:
                    ep = graph.get_node(e.target_id)
                    if ep:
                        eps.append(f"`{ep.label}`")
                lines.append(f"- **Endpoints:** {', '.join(eps)}\n")

            lines.append("\n")

        return "\n".join(lines) + "\n"

    def _section_ai_guide(self, graph: Graph) -> str:
        lines = ["## Guia para Agentes de IA\n"]
        lines.append(
            "Este documento é gerado automaticamente pelo **Code Atlas**. "
            "Use-o junto com a ferramenta `atlas_get_context` para navegar no grafo.\n"
        )

        # API endpoints para IA
        lines.append("### API de Contexto (para Agentes)\n\n")
        lines.append("O servidor Code Atlas expõe endpoints de contexto estruturado:\n\n")
        lines.append("| Endpoint | Descrição |\n")
        lines.append("|----------|-----------|\n")
        lines.append(
            "| `GET /api/context/{node_id}` | ContextPackage completo de um nó (callers, callees, deps, endpoints) |\n"
        )
        lines.append("| `GET /api/node/{node_id}` | Dados do nó + arestas conectadas |\n")
        lines.append("| `GET /api/search?q=nome` | Busca por label, tipo, tag ou arquivo |\n")
        lines.append("| `GET /api/graph` | Grafo completo em formato Cytoscape JSON |\n")
        lines.append('| `GET /api/docs/raw` | Este documento como JSON `{"markdown": ...}` |\n\n')
        lines.append(
            "> **Dica para IAs:** Para diagnosticar um bug em qualquer endpoint, consulte primeiro\n"
            "> `GET /api/context/{method_node_id}` do método do Controller. O campo\n"
            "> `structural_context.callees` mostra quais métodos do Service são chamados.\n"
            "> Depois consulte o context do método do Service para ver seus `depends_on`\n"
            "> (que apontam para Models/DTOs com possíveis erros de mapping).\n\n"
        )

        # Fluxo de uma requisição
        endpoints = graph.nodes_by_type(NodeType.ENDPOINT)
        if endpoints:
            lines.append("### Como Rastrear uma Requisição\n")
            lines.append(
                "Para entender o fluxo completo de qualquer endpoint:\n"
                "1. Encontre o endpoint na tabela acima\n"
                "2. Localize o método Java correspondente no Controller\n"
                "3. Siga as arestas `CALLS` para o(s) Service(s)\n"
                "4. Verifique os DTOs de entrada/saída\n"
                "5. O Model/Entity é o objeto central de domínio\n\n"
            )

        # Mapa de onde procurar bugs por categoria
        lines.append("### Onde Procurar por Tipo de Problema\n\n")
        lines.append("| Problema | Onde Verificar |\n")
        lines.append("|----------|----------------|\n")
        lines.append("| Bug no retorno de dados | Service + método `toResponseDTO()` |\n")
        lines.append("| Erro de validação (400) | Service + RequestDTO |\n")
        lines.append("| Endpoint não encontrado (404) | Controller + `@RequestMapping` |\n")
        lines.append(
            "| Erro na estrutura do endpoint | Controller + `@GetMapping`/`@PostMapping` |\n"
        )
        lines.append("| Dados incorretos na resposta | Service + ResponseDTO |\n")
        lines.append("| Problema de persistência | Repository + Model/Entity |\n\n")

        # Referências rápidas
        classes = graph.nodes_by_type(NodeType.CLASS)
        controllers = [c for c in classes if "controller" in c.tags]
        services = [c for c in classes if "service" in c.tags]
        if controllers or services:
            lines.append("### Referências Rápidas\n\n")
            if controllers:
                for ctrl in controllers:
                    lines.append(
                        f"- **{ctrl.label}** — `{ctrl.file_path}:{ctrl.line_start}` — "
                        f"{len(self._children_of(graph, ctrl, NodeType.METHOD))} métodos\n"
                    )
            if services:
                for svc in services:
                    lines.append(
                        f"- **{svc.label}** — `{svc.file_path}:{svc.line_start}` — "
                        f"{len(self._children_of(graph, svc, NodeType.METHOD))} métodos\n"
                    )
            lines.append("\n")

        return "\n".join(lines)

    # ── Context JSON (para IA) ────────────────────────────────────────────────

    def _build_context(self, graph: Graph) -> dict:
        """Estrutura JSON compacta para consumo por agentes de IA."""
        s = graph.stats
        context: dict = {
            "project": graph.name,
            "generated_at": datetime.now().isoformat(),
            "stats": s,
            "layers": {},
            "endpoints": [],
            "call_chains": [],
            "files": [],
        }

        # Camadas
        for tag, label in [
            ("controller", "controllers"),
            ("service", "services"),
            ("repository", "repositories"),
            ("entity", "entities"),
        ]:
            nodes = [
                {"name": n.label, "file": n.file_path, "line": n.line_start}
                for n in graph.nodes.values()
                if tag in n.tags and n.type == NodeType.CLASS
            ]
            if nodes:
                context["layers"][label] = nodes

        # Endpoints com cadeia completa
        for ep in sorted(graph.nodes_by_type(NodeType.ENDPOINT), key=lambda n: n.label):
            impl = self._find_endpoint_method(graph, ep)
            chain: list[dict] = []
            if impl:
                chain.append(
                    {
                        "type": "controller_method",
                        "name": impl.label,
                        "signature": impl.signature or "",
                        "file": impl.file_path,
                        "line": impl.line_start,
                    }
                )
                for edge in graph.edges_from(impl.id):
                    if edge.type == EdgeType.CALLS:
                        called = graph.get_node(edge.target_id)
                        if called:
                            chain.append(
                                {
                                    "type": "service_call",
                                    "name": called.label,
                                    "signature": called.signature or "",
                                    "via": edge.metadata.get("via", ""),
                                    "file": called.file_path,
                                    "line": called.line_start,
                                }
                            )

            context["endpoints"].append(
                {
                    "label": ep.label,
                    "http_method": ep.metadata.get("http_method", ""),
                    "path": ep.metadata.get("path", ""),
                    "chain": chain,
                }
            )

        # Arquivos
        for file_node in graph.nodes_by_type(NodeType.FILE):
            children = [
                graph.get_node(e.target_id)
                for e in graph.edges_from(file_node.id)
                if e.type == EdgeType.DEFINES
            ]
            context["files"].append(
                {
                    "path": file_node.file_path,
                    "symbols": [
                        {"type": c.type.value, "name": c.label}
                        for c in children
                        if c and c.type != NodeType.VARIABLE
                    ],
                }
            )

        return context

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _find_endpoint_method(self, graph: Graph, ep_node: Node) -> Node | None:
        """Encontra a função/método que implementa o endpoint (funciona para Java e Python)."""
        # Arestas DEFINES apontam de function/method → endpoint
        for edge in graph.edges:
            if edge.target_id == ep_node.id and edge.type == EdgeType.DEFINES:
                method = graph.get_node(edge.source_id)
                if method and method.type in (NodeType.METHOD, NodeType.FUNCTION):
                    return method
        return None

    def _children_of(self, graph: Graph, parent: Node, child_type: NodeType) -> list[Node]:
        """Retorna filhos diretos de um nó de um tipo específico."""
        result = []
        for edge in graph.edges_from(parent.id):
            if edge.type == EdgeType.DEFINES:
                child = graph.get_node(edge.target_id)
                if child and child.type == child_type:
                    result.append(child)
        return result
