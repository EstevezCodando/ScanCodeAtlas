"""Testes para parsers Python, Markdown e Java."""

from __future__ import annotations

from pathlib import Path

from codeatlas.parsers.java_parser import JavaParser
from codeatlas.parsers.markdown_parser import MarkdownParser, _extract_wikilinks
from codeatlas.parsers.python_parser import PythonParser

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_project"


# ---------------------------------------------------------------------------
# PythonParser
# ---------------------------------------------------------------------------


class TestPythonParser:
    def setup_method(self) -> None:
        self.parser = PythonParser()

    def test_supported_extensions(self) -> None:
        assert ".py" in self.parser.supported_extensions
        assert ".pyi" in self.parser.supported_extensions

    def test_language(self) -> None:
        assert self.parser.language == "python"

    def test_parse_simple_function(self) -> None:
        source = '''
def hello(name: str) -> str:
    """Diz ola."""
    return f"Hello {name}"
'''
        result = self.parser.parse("src/hello.py", source)
        funcs = [s for s in result.symbols if s.kind == "function"]
        assert len(funcs) == 1
        assert funcs[0].name == "hello"
        assert "Diz ola" in funcs[0].docstring
        assert "str" in funcs[0].signature

    def test_parse_class_with_methods(self) -> None:
        source = '''
class MyClass:
    """Uma classe."""
    x: int = 0

    def method_a(self) -> None:
        """Metodo A."""
        pass

    def method_b(self, value: int) -> int:
        return value * 2
'''
        result = self.parser.parse("src/myclass.py", source)
        classes = [s for s in result.symbols if s.kind == "class"]
        methods = [s for s in result.symbols if s.kind == "method"]
        assert len(classes) == 1
        assert classes[0].name == "MyClass"
        assert "Uma classe" in classes[0].docstring
        assert len(methods) == 2
        method_names = {m.name for m in methods}
        assert "method_a" in method_names
        assert "method_b" in method_names

    def test_parse_imports(self) -> None:
        source = """
import os
import sys
from pathlib import Path
from typing import Optional, List
from . import utils
"""
        result = self.parser.parse("src/main.py", source)
        modules = {i.module_name for i in result.imports}
        assert "os" in modules
        assert "sys" in modules
        assert "pathlib" in modules
        assert "typing" in modules

    def test_parse_relative_import(self) -> None:
        source = "from . import utils\nfrom ..core import models\n"
        result = self.parser.parse("src/cli/main.py", source)
        relative = [i for i in result.imports if i.is_relative]
        assert len(relative) == 2

    def test_parse_async_function(self) -> None:
        source = '''
async def fetch_data(url: str) -> dict:
    """Busca dados assincronamente."""
    pass
'''
        result = self.parser.parse("src/fetch.py", source)
        funcs = [s for s in result.symbols if s.kind == "function"]
        assert len(funcs) == 1
        assert funcs[0].is_async is True
        assert "async def" in funcs[0].signature

    def test_parse_module_variables(self) -> None:
        source = """
VERSION: str = "1.0"
DEBUG = False
MAX_SIZE: int = 100
"""
        result = self.parser.parse("src/config.py", source)
        vars_ = [s for s in result.symbols if s.kind == "variable"]
        names = {v.name for v in vars_}
        assert "VERSION" in names
        assert "DEBUG" in names
        assert "MAX_SIZE" in names

    def test_parse_module_node(self) -> None:
        source = '"""Meu modulo."""\nx = 1\n'
        result = self.parser.parse("src/mymod.py", source)
        modules = [s for s in result.symbols if s.kind == "module"]
        assert len(modules) == 1
        assert "Meu modulo" in modules[0].docstring

    def test_parse_syntax_error(self) -> None:
        source = "def broken(: invalid syntax"
        result = self.parser.parse("bad.py", source)
        assert result.has_errors
        assert len(result.errors) > 0

    def test_parse_auth_fixture(self) -> None:
        auth_file = FIXTURES / "src" / "auth.py"
        result = self.parser.parse_file(auth_file, FIXTURES)
        assert not result.has_errors

        classes = [s for s in result.symbols if s.kind == "class"]
        assert any(c.name == "AuthService" for c in classes)

        functions = [s for s in result.symbols if s.kind in ("function", "method")]
        func_names = {f.name for f in functions}
        assert "authenticate" in func_names
        assert "validate_token" in func_names

        imports = {i.module_name for i in result.imports}
        assert "hashlib" in imports

    def test_qualified_names_for_methods(self) -> None:
        source = """
class Outer:
    def method(self) -> None:
        pass
"""
        result = self.parser.parse("src/outer.py", source)
        methods = [s for s in result.symbols if s.kind == "method"]
        assert any("Outer" in m.qualified_name for m in methods)

    def test_decorated_function(self) -> None:
        source = """
@property
def my_prop(self) -> str:
    return self._val

@staticmethod
def static_method() -> None:
    pass
"""
        result = self.parser.parse("src/deco.py", source)
        funcs = [s for s in result.symbols if s.kind in ("function", "method")]
        decorated = [f for f in funcs if f.decorators]
        assert len(decorated) >= 1

    def test_parse_result_properties(self) -> None:
        source = """
class A:
    def m(self): pass
def f(): pass
x = 1
"""
        result = self.parser.parse("src/mix.py", source)
        assert len(result.functions) >= 2
        assert len(result.classes) >= 1
        assert len(result.variables) >= 1


# ---------------------------------------------------------------------------
# MarkdownParser
# ---------------------------------------------------------------------------


class TestMarkdownParser:
    def setup_method(self) -> None:
        self.parser = MarkdownParser()

    def test_supported_extensions(self) -> None:
        assert ".md" in self.parser.supported_extensions

    def test_language(self) -> None:
        assert self.parser.language == "markdown"

    def test_parse_simple_note(self) -> None:
        source = "# Minha Nota\n\nConteudo aqui.\n"
        result = self.parser.parse("notes/my-note.md", source)
        notes = [s for s in result.symbols if s.kind == "note"]
        assert len(notes) == 1
        assert notes[0].name == "Minha Nota"

    def test_parse_with_frontmatter(self) -> None:
        source = "---\ntitle: Nota com Frontmatter\ntags: [python, test]\n---\n\nConteudo.\n"
        result = self.parser.parse("notes/fm.md", source)
        notes = [s for s in result.symbols if s.kind == "note"]
        assert len(notes) == 1
        assert notes[0].name == "Nota com Frontmatter"
        assert "python" in notes[0].tags

    def test_parse_wikilinks(self) -> None:
        source = "# Nota\n\nVer [[OutraNote]] e tambem [[Code|alias]] para detalhes.\n"
        result = self.parser.parse("notes/links.md", source)
        note = next(s for s in result.symbols if s.kind == "note")
        wikilinks = note.metadata.get("wikilinks", [])
        targets = {w["target"] for w in wikilinks}
        assert "OutraNote" in targets
        assert "Code" in targets

    def test_parse_headings_as_concepts(self) -> None:
        source = "# Titulo\n\n## Secao 1\n\n### Subsecao\n\nTexto.\n"
        result = self.parser.parse("notes/headings.md", source)
        concepts = [s for s in result.symbols if s.kind == "concept"]
        names = {c.name for c in concepts}
        assert "Secao 1" in names
        assert "Subsecao" in names

    def test_parse_fixture_decisions(self) -> None:
        dec_file = FIXTURES / "docs" / "decisions.md"
        result = self.parser.parse_file(dec_file, FIXTURES)
        notes = [s for s in result.symbols if s.kind == "note"]
        assert len(notes) == 1
        assert "Autenticacao" in notes[0].name or "autenticacao" in notes[0].name.lower()

    def test_wikilink_with_alias(self) -> None:
        links = _extract_wikilinks("[[Target|Apelido]] e [[Outro]]")
        assert len(links) == 2
        assert links[0]["target"] == "Target"
        assert links[0]["alias"] == "Apelido"
        assert links[1]["target"] == "Outro"
        assert links[1]["alias"] == ""

    def test_summary_truncated(self) -> None:
        long_content = "Linha de conteudo. " * 50
        source = f"# Titulo\n\n{long_content}\n"
        result = self.parser.parse("notes/long.md", source)
        note = next(s for s in result.symbols if s.kind == "note")
        assert len(note.docstring) <= 310  # max 300 + margem

    def test_title_from_filename_fallback(self) -> None:
        source = "Sem heading aqui.\n"
        result = self.parser.parse("notes/my-awesome-note.md", source)
        note = next(s for s in result.symbols if s.kind == "note")
        # Deve usar o nome do arquivo como título
        assert "my" in note.name.lower() or "awesome" in note.name.lower()


# ---------------------------------------------------------------------------
# JavaParser
# ---------------------------------------------------------------------------

_SPRING_CONTROLLER = """\
package com.example.api.controllers;

import com.example.api.dtos.ItemDTO;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/items")
public class ItemController {

    private final ItemService itemService;

    public ItemController(ItemService itemService) {
        this.itemService = itemService;
    }

    @GetMapping
    public ResponseEntity<List<ItemDTO>> listar() {
        return ResponseEntity.ok(itemService.listar());
    }

    @PostMapping
    public ResponseEntity<ItemDTO> criar(@RequestBody ItemDTO dto) {
        return ResponseEntity.status(201).body(itemService.criar(dto));
    }

    @GetMapping("/{id}")
    public ResponseEntity<ItemDTO> buscar(@PathVariable Long id) {
        return ResponseEntity.ok(itemService.buscar(id));
    }

    @PutMapping("/{id}")
    public ResponseEntity<ItemDTO> atualizar(@PathVariable Long id, @RequestBody ItemDTO dto) {
        return ResponseEntity.ok(itemService.atualizar(id, dto));
    }

    @DeleteMapping("/{id}")
    public ResponseEntity<Void> deletar(@PathVariable Long id) {
        itemService.deletar(id);
        return ResponseEntity.noContent().build();
    }
}
"""

_SPRING_SERVICE = """\
package com.example.api.services;

import org.springframework.stereotype.Service;

@Service
public class ItemService {
    public Object listar() { return null; }
    public Object criar(Object dto) { return null; }
    public Object buscar(Long id) { return null; }
    public Object atualizar(Long id, Object dto) { return null; }
    public void deletar(Long id) {}
}
"""

_JPA_ENTITY = """\
package com.example.api.models;

import jakarta.persistence.*;
import lombok.*;

@Entity
@Table(name = "items")
@Data
@NoArgsConstructor
@AllArgsConstructor
public class Item {
    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    private String nome;
    private Double preco;
}
"""


class TestJavaParser:
    def setup_method(self) -> None:
        self.parser = JavaParser()

    def test_supported_extensions(self) -> None:
        assert ".java" in self.parser.supported_extensions

    def test_language(self) -> None:
        assert self.parser.language == "java"

    def test_parse_package(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        classes = [s for s in result.symbols if s.kind == "class"]
        assert any("com.example" in c.qualified_name for c in classes)

    def test_detects_rest_controller(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        classes = [s for s in result.symbols if s.kind == "class"]
        ctrl = next(c for c in classes if c.name == "ItemController")
        assert "controller" in ctrl.tags
        assert "RestController" in ctrl.decorators

    def test_detects_service(self) -> None:
        result = self.parser.parse("ItemService.java", _SPRING_SERVICE)
        classes = [s for s in result.symbols if s.kind == "class"]
        svc = next(c for c in classes if c.name == "ItemService")
        assert "service" in svc.tags

    def test_detects_jpa_entity(self) -> None:
        result = self.parser.parse("Item.java", _JPA_ENTITY)
        classes = [s for s in result.symbols if s.kind == "class"]
        entity = next(c for c in classes if c.name == "Item")
        assert "entity" in entity.tags
        assert "lombok" in entity.tags

    def test_extracts_all_endpoints(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        endpoints = [s for s in result.symbols if s.kind == "endpoint"]
        assert len(endpoints) == 5

    def test_endpoint_http_methods(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        endpoints = {s.name for s in result.symbols if s.kind == "endpoint"}
        assert "GET /items" in endpoints
        assert "POST /items" in endpoints
        assert "GET /items/{id}" in endpoints
        assert "PUT /items/{id}" in endpoints
        assert "DELETE /items/{id}" in endpoints

    def test_endpoint_combines_class_and_method_paths(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        endpoints = {s.name for s in result.symbols if s.kind == "endpoint"}
        # Class-level @RequestMapping("/items") + method @GetMapping("/{id}") = /items/{id}
        assert "GET /items/{id}" in endpoints
        # Must NOT appear without the base path
        assert not any("GET /{id}" == ep for ep in endpoints)

    def test_extracts_imports(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        modules = {i.module_name for i in result.imports}
        assert "com.example.api.dtos.ItemDTO" in modules
        assert "org.springframework.web.bind.annotation.*" in modules

    def test_extracts_class_fields(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        variables = [s for s in result.symbols if s.kind == "variable"]
        assert any(v.name == "itemService" for v in variables)

    def test_extracts_methods(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        methods = {s.name for s in result.symbols if s.kind == "method"}
        assert "listar" in methods
        assert "criar" in methods
        assert "buscar" in methods
        assert "atualizar" in methods
        assert "deletar" in methods

    def test_method_decorators_captured(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        methods = [s for s in result.symbols if s.kind == "method"]
        listar = next(m for m in methods if m.name == "listar")
        assert "GetMapping" in listar.decorators
        atualizar = next(m for m in methods if m.name == "atualizar")
        assert "PutMapping" in atualizar.decorators

    def test_no_errors(self) -> None:
        result = self.parser.parse("ItemController.java", _SPRING_CONTROLLER)
        assert not result.has_errors
