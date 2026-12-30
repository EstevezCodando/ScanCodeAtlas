"""
Parser Java para o Code Atlas.

Extrai via regex (sem Tree-Sitter):
  - Pacote e imports
  - Classes, interfaces, enums, records com suas anotações
  - Métodos e construtores com assinatura completa e anotações
  - Campos (fields) com tipo e anotações
  - Endpoints REST (Spring: @GetMapping, @PostMapping, etc.)
  - Contratos (interfaces, @FeignClient, etc.)

Detecta padrões Spring Boot:
  @RestController / @Controller  → NodeType.CLASS + tag "controller"
  @Service                        → tag "service"
  @Repository                     → tag "repository"
  @Component                      → tag "component"
  @Entity / @Table                → tag "entity"
  @GetMapping / @PostMapping …    → NodeType.ENDPOINT
  @Data / @Getter / @Setter       → tag "lombok"
"""

from __future__ import annotations

import re

from codeatlas.parsers.base import AbstractParser, ImportInfo, ParseResult, SymbolInfo

# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------

_PACKAGE_RE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.MULTILINE)
_IMPORT_RE = re.compile(r"^\s*import\s+(?:static\s+)?([\w.*]+)\s*;", re.MULTILINE)

# Anotações — captura @Annotation ou @Annotation("value") ou @Annotation(path="/x")
_ANNOTATION_RE = re.compile(
    r'@([\w]+)(?:\s*\(\s*(?:["\']([^"\']*)["\']|value\s*=\s*["\']([^"\']*)["\']|([^)]*))?\s*\))?'
)

# Declarações de classe/interface/enum/record
_CLASS_RE = re.compile(
    r"(?:^|\n)((?:\s*(?:@[\w]+(?:\([^)]*\))?\s*)*)?"
    r"\s*(?:public|protected|private|abstract|final|static)?\s*"
    r"(?:public|protected|private|abstract|final|static)?\s*"
    r"(class|interface|enum|record)\s+(\w+)"
    r"(?:\s*<[^>]*>)?"  # generics
    r"(?:\s+extends\s+([\w<>, ]+))?"  # extends
    r"(?:\s+implements\s+([\w<>, ]+))?"  # implements
    r"\s*\{)",
    re.MULTILINE,
)

# Métodos: visibilidade retorno nome(params) + throws?
_METHOD_RE = re.compile(
    r"(?:^|(?<=\n))([ \t]*)"  # indentação
    r"((?:@[\w]+(?:\([^)]*\))?\s*\n\s*)*)"  # anotações antes
    r"\s*(?:public|protected|private|static|final|synchronized|abstract|default|native|\s)+"
    r"([\w<>\[\], ?.]+?)\s+"  # tipo de retorno
    r"(\w+)\s*"  # nome do método
    r"\(([^)]*)\)"  # parâmetros
    r"(?:\s+throws\s+[\w, ]+)?"  # throws
    r"\s*(?:\{|;)",  # abre bloco ou abstract
    re.MULTILINE,
)

# Chamadas de método sobre objetos: objetoRef.nomeMetodo(
_METHOD_CALL_RE = re.compile(r"\b([a-z]\w*)\.([a-zA-Z]\w*)\s*\(", re.MULTILINE)

# Campos: tipo nome;  ou  tipo nome = valor;
_FIELD_RE = re.compile(
    r"^[ \t]+"
    r"(?:private|protected|public|static|final|transient|volatile|\s)+"
    r"([\w<>\[\]?.]+)\s+"
    r"(\w+)"
    r"(?:\s*=\s*[^;]+)?\s*;",
    re.MULTILINE,
)

# Mapeamentos Spring REST
_SPRING_MAPPINGS: dict[str, str] = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
    "RequestMapping": "ANY",
}

# Estereótipos Spring
_SPRING_STEREOTYPES: dict[str, str] = {
    "RestController": "controller",
    "Controller": "controller",
    "Service": "service",
    "Repository": "repository",
    "Component": "component",
    "Configuration": "configuration",
    "SpringBootApplication": "entrypoint",
}

# Anotações de entidade JPA
_JPA_ANNOTATIONS = {"Entity", "Table", "MappedSuperclass", "Embeddable"}

# Anotações Lombok
_LOMBOK_ANNOTATIONS = {
    "Data",
    "Getter",
    "Setter",
    "Builder",
    "AllArgsConstructor",
    "NoArgsConstructor",
    "RequiredArgsConstructor",
    "ToString",
    "EqualsAndHashCode",
    "Value",
}


class JavaParser(AbstractParser):
    """Parser regex para arquivos Java."""

    @property
    def supported_extensions(self) -> list[str]:
        return [".java"]

    @property
    def language(self) -> str:
        return "java"

    def parse(self, file_path: str, source: str) -> ParseResult:
        """Extrai símbolos Java do fonte: pacote, imports, classes, métodos e campos."""
        result = ParseResult(file_path=file_path, language="java")
        lines = source.splitlines()
        package = _parse_package_imports(file_path, source, result)
        classes_found = _parse_classes(file_path, source, package, lines, result)
        _parse_methods(file_path, source, package, classes_found, result)
        _parse_fields(file_path, source, package, classes_found, result)
        return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _line_of(source: str, pos: int) -> int:
    """Retorna o número de linha (1-based) de uma posição no texto."""
    return source[:pos].count("\n") + 1


def _extract_annotations(text: str) -> list[str]:
    """Extrai lista de '@Annotation' encontradas no texto."""
    found = []
    for m in _ANNOTATION_RE.finditer(text):
        name = m.group(1)
        # Ignora palavras como 'Override' sem valor semântico de estrutura
        if name[0].isupper():
            found.append(name)
    return list(dict.fromkeys(found))  # dedup preservando ordem


def _tags_from_annotations(annotations: list[str]) -> list[str]:
    """Converte anotações em tags semânticas."""
    tags = []
    for ann in annotations:
        if ann in _SPRING_STEREOTYPES:
            tags.append(_SPRING_STEREOTYPES[ann])
        if ann in _JPA_ANNOTATIONS:
            tags.append("entity")
        if ann in _LOMBOK_ANNOTATIONS:
            tags.append("lombok")
        if ann in {"RequestMapping", "RestController"}:
            if "rest" not in tags:
                tags.append("rest")
    # Tipos de DTO
    return list(dict.fromkeys(tags))


def _extract_endpoint(annotations: list[str]) -> tuple[str, str] | None:
    """Detecta mapeamento HTTP e retorna (método, path). (legado)"""
    for ann in annotations:
        if ann in _SPRING_MAPPINGS:
            return (_SPRING_MAPPINGS[ann], "")
    return None


# Regex para anotações Spring com path: @GetMapping("/path") ou @GetMapping(value="/path")
_SPRING_ENDPOINT_RE = re.compile(
    r"@(GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping|RequestMapping)"
    r'(?:\s*\(\s*(?:value\s*=\s*)?["\']([^"\']*)["\'])?',
    re.MULTILINE,
)

# Path no nível de classe: @RequestMapping("/base")
_CLASS_PATH_RE = re.compile(
    r'@RequestMapping\s*\(\s*(?:value\s*=\s*)?["\']([^"\']*)["\']',
    re.MULTILINE,
)


def _extract_spring_endpoint(pre_text: str) -> tuple[str, str] | None:
    """
    Extrai método HTTP e path de anotações Spring no texto imediatamente
    antes de uma declaração de método.
    Retorna (HTTP_METHOD, path) ou None.
    """
    # Procura de trás para frente — a última anotação relevante é a do método
    matches = list(_SPRING_ENDPOINT_RE.finditer(pre_text))
    if not matches:
        return None
    m = matches[-1]  # a mais próxima do método
    ann_name = m.group(1)
    path = m.group(2) or ""
    return (_SPRING_MAPPINGS.get(ann_name, "ANY"), path)


def _get_class_path(class_path: str) -> str:
    """Retorna o path de @RequestMapping no nível de classe."""
    return class_path


def _immediate_pre_annotations(source: str, method_start: int) -> str:
    """
    Retorna o bloco de texto imediatamente antes de method_start,
    limitado às linhas que contêm apenas anotações, espaços e modificadores.
    Pára ao encontrar uma linha em branco, fechamento de chave ou código real.
    """
    lines_before = source[:method_start].splitlines()
    result_lines = []

    for line in reversed(lines_before):
        stripped = line.strip()
        # Para em linhas vazias ou final de bloco
        if not stripped or stripped in ("}", "{", "*/", "*/;"):
            break
        # Para em comentários de bloco
        if stripped.startswith("/*") or stripped.startswith("*"):
            break
        result_lines.append(line)

    return "\n".join(reversed(result_lines))


def _is_lombok_accessor(name: str, ret_type: str, params: str) -> bool:
    """Heurística para ignorar getters/setters triviais."""
    if (name.startswith("get") or name.startswith("is")) and not params.strip():
        return True
    if name.startswith("set") and params.strip():
        return True
    return False


def _extract_method_body(source: str, match_end: int) -> str:
    """
    Extrai o texto do corpo de um método (entre { e }).
    match_end aponta para logo após o '{' ou ';' do cabeçalho.
    """
    # Verifica se o último char não-espaço antes de match_end é '{'
    pre = source[max(0, match_end - 80) : match_end].rstrip()
    if not pre.endswith("{"):
        return ""  # método abstrato ou interface

    depth = 1
    pos = match_end
    while pos < len(source) and depth > 0:
        ch = source[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == '"':
            # Pula string literal
            pos += 1
            while pos < len(source) and source[pos] != '"':
                if source[pos] == "\\":
                    pos += 1
                pos += 1
        elif ch == "'":
            # Pula char literal
            pos += 1
            while pos < len(source) and source[pos] != "'":
                if source[pos] == "\\":
                    pos += 1
                pos += 1
        pos += 1

    return source[match_end : pos - 1] if depth == 0 else source[match_end:pos]


def _extract_java_calls(body: str) -> list[list[str]]:
    """
    Extrai chamadas no padrão 'objetoRef.nomeMetodo(' do corpo de um método.
    Retorna lista de [obj_ref, method_name].
    Ignora chamadas em maiúsculas (ex: ClassName.staticMethod).
    """
    return [
        [m.group(1), m.group(2)]
        for m in _METHOD_CALL_RE.finditer(body)
        # obj_ref começa com minúsculo (instância), não classe estática
        if m.group(1)[0].islower()
    ]


def _estimate_class_end(source: str, start_pos: int, lines: list[str]) -> int:
    """Estima linha de fim da classe contando chaves."""
    depth = 0
    pos = start_pos
    while pos < len(source):
        ch = source[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth <= 0:
                return source[:pos].count("\n") + 1
        pos += 1
    return len(lines)


# ---------------------------------------------------------------------------
# Fases do parse (extraídas de JavaParser.parse para testabilidade)
# ---------------------------------------------------------------------------


def _parse_package_imports(file_path: str, source: str, result: "ParseResult") -> str:
    """Extrai o pacote e os imports do fonte Java. Preenche result.imports. Retorna o pacote."""
    pkg_match = _PACKAGE_RE.search(source)
    package = pkg_match.group(1) if pkg_match else ""

    for m in _IMPORT_RE.finditer(source):
        module = m.group(1)
        alias = module.split(".")[-1] if "." in module else ""
        result.imports.append(
            ImportInfo(
                file_path=file_path,
                module_name=module,
                alias=alias if not module.endswith("*") else "",
                line=_line_of(source, m.start()),
            )
        )
    return package


def _parse_classes(
    file_path: str,
    source: str,
    package: str,
    lines: list[str],
    result: "ParseResult",
) -> list:
    """Extrai classes, interfaces, enums e records. Preenche result.symbols. Retorna classes_found.

    Cada entrada de classes_found é (line_num, name, kind, annotations, class_path).
    """
    classes_found: list[tuple] = []

    for m in _CLASS_RE.finditer(source):
        raw_block = m.group(0)
        kind = m.group(2)
        name = m.group(3)
        extends_ = (m.group(4) or "").strip()
        impls = [x.strip() for x in (m.group(5) or "").split(",") if x.strip()]
        line_num = _line_of(source, m.start())

        annotations = _extract_annotations(raw_block)
        tags = _tags_from_annotations(annotations)
        if kind == "interface":
            tags.append("interface")
        elif kind == "enum":
            tags.append("enum")
        elif kind == "record":
            tags.append("record")

        qualified = f"{package}.{name}" if package else name
        node_kind = "contract" if kind == "interface" else "class"

        result.symbols.append(
            SymbolInfo(
                kind=node_kind,
                name=name,
                qualified_name=qualified,
                file_path=file_path,
                line_start=line_num,
                line_end=_estimate_class_end(source, m.end(), lines),
                parent=package,
                decorators=annotations,
                tags=tags,
                metadata={
                    "package": package,
                    "extends": extends_,
                    "implements": impls,
                    "java_kind": kind,
                },
            )
        )

        class_path = ""
        cp_match = _CLASS_PATH_RE.search(raw_block)
        if cp_match:
            class_path = cp_match.group(1)
        classes_found.append((line_num, name, kind, annotations, class_path))

    return classes_found


def _parse_methods(
    file_path: str,
    source: str,
    package: str,
    classes_found: list,
    result: "ParseResult",
) -> None:
    """Extrai métodos (e endpoints Spring) das classes encontradas. Preenche result.symbols."""
    if not classes_found:
        return

    primary_class = classes_found[0][1]
    primary_pkg = f"{package}.{primary_class}" if package else primary_class

    for m in _METHOD_RE.finditer(source):
        ret_type = m.group(3).strip()
        meth_name = m.group(4)
        params = m.group(5).strip()
        line_num = _line_of(source, m.start())

        if _is_lombok_accessor(meth_name, ret_type, params):
            continue

        ann_text = m.group(2) or ""
        annotations = _extract_annotations(ann_text)
        endpoint_info = _extract_spring_endpoint(ann_text)
        body = _extract_method_body(source, m.end())
        method_calls = _extract_java_calls(body)

        sig = f"{ret_type} {meth_name}({params})"
        qualified = f"{primary_pkg}.{meth_name}"
        kind = "method" if primary_class else "function"
        tags: list[str] = []

        if endpoint_info:
            method_http, path = endpoint_info
            class_path = _get_class_path(classes_found[0][4])
            full_path = (class_path + path).replace("//", "/") or f"/{meth_name.lower()}"
            result.symbols.append(
                SymbolInfo(
                    kind="endpoint",
                    name=f"{method_http} {full_path}",
                    qualified_name=f"endpoint:{qualified}",
                    file_path=file_path,
                    line_start=line_num,
                    line_end=line_num,
                    signature=sig,
                    parent=primary_pkg,
                    decorators=annotations,
                    tags=["rest", method_http.lower()],
                    metadata={
                        "http_method": method_http,
                        "path": full_path,
                        "java_method": meth_name,
                    },
                )
            )
            tags.append("endpoint")

        result.symbols.append(
            SymbolInfo(
                kind=kind,
                name=meth_name,
                qualified_name=qualified,
                file_path=file_path,
                line_start=line_num,
                line_end=line_num,
                signature=sig,
                parent=primary_pkg,
                decorators=annotations,
                tags=tags,
                metadata={"return_type": ret_type, "params": params, "method_calls": method_calls},
            )
        )


def _parse_fields(
    file_path: str,
    source: str,
    package: str,
    classes_found: list,
    result: "ParseResult",
) -> None:
    """Extrai campos de instância das classes. Preenche result.symbols. Ignora constantes ENUM."""
    if not classes_found:
        return

    primary_pkg = f"{package}.{classes_found[0][1]}" if package else classes_found[0][1]

    for m in _FIELD_RE.finditer(source):
        field_type = m.group(1).strip()
        field_name = m.group(2)
        line_num = _line_of(source, m.start())
        if field_name[0].isupper() and "_" in field_name:
            continue  # constante ENUM (ex: ALL_CAPS)
        result.symbols.append(
            SymbolInfo(
                kind="variable",
                name=field_name,
                qualified_name=f"{primary_pkg}.{field_name}",
                file_path=file_path,
                line_start=line_num,
                line_end=line_num,
                parent=primary_pkg,
                metadata={"field_type": field_type},
            )
        )
