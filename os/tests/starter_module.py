#!/usr/bin/env python3
"""Check literal NixithOS starter modules without running a Nix expression or command."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.starter_module import MAX_BINDINGS, MAX_BYTES, MAX_DEPTH, MAX_PACKAGES, inspect  # noqa: E402


def module(items="with pkgs; [ delta zebra ]", options="", arguments="pkgs, lib, ..."):
    return "{" + arguments + "}: { environment.systemPackages = " + items + "; " + options + " }"


class Starter(unittest.TestCase):
    def reject(self, sources):
        for i, source in enumerate(sources):
            with self.subTest(case=i):
                with self.assertRaises(ValueError) as error:
                    inspect(source)
                self.assertNotIn("do-not-disclose", str(error.exception))

    def test_scoped_names_and_skipped_options(self):
        text = module("with pkgs; [ zebra alpha-2 sample_x End ]", """
            settings = {
                order.mode = lib.mkDefault "do-not-disclose";
                alpha = { visible = true; };
            };
            other.enable = lib.mkDefault false;
            settings.extra = "PRIVATE [] # ; /* */";
            """)
        self.assertEqual(inspect(text), (
            ("zebra", "alpha-2", "sample_x", "End"),
            ("other.enable", "settings.alpha.visible", "settings.extra", "settings.order.mode")))

    def test_explicit_names_template_and_nested_environment(self):
        text = module("[pkgs.zeta pkgs.alpha]", arguments="pkgs,...")
        self.assertEqual(inspect(text), (("zeta", "alpha"), ()))
        nested = """{lib, pkgs, ...}: {
            environment = {
                note = "environment.systemPackages = [pkgs.fake];";
                systemPackages = [pkgs.zeta pkgs.alpha];
            };
        }"""
        self.assertEqual(inspect(nested), (("zeta", "alpha"), ("environment.note",)))

    def test_comments_are_opaque_and_crlf_is_supported(self):
        text = module("with /* fake ] */ pkgs; [ a # ] ; evil = true;\n b ]",
                      "# Пример: environment.systemPackages = [pkgs.other];\n"
                      "/* a = true;\n b = true; */")
        self.assertEqual(inspect(text.replace("\n", "\r\n")), (("a", "b"), ()))

    def test_reject_ambiguous_names_and_dynamic_lists(self):
        self.reject(module(items) for items in (
            "with pkgs; []", "with pkgs; [ a a ]", "[pkgs.a pkgs.a]", "[a b]",
            "[pkgs.a b]", "with pkgs; [a pkgs.b]", "with pkgs; [pkgs]", "with pkgs; [map]",
            "[pkgs.group.attr]", "[pkgs.a] ++ [pkgs.b]", "with pkgs; [lib]",
            "lib.mkDefault [pkgs.a]", "with pkgs; [a, b]", "rec { x = true; }",
            "[pkgs.a (import ./do-not-disclose)]", "builtins.readFile ./do-not-disclose",
            "let a = pkgs.b; in [a]", "with pkgs; [ _program ]", "[pkgs.\"do-not-disclose\"]",
            "with pkgs; [true]", "with pkgs; [builtins]", "with pkgs; [ a ] ++ pkgs.b",
            "with pkgs; [ a b", "with pkgs; [ /* unclosed comment ]"))

    def test_reject_duplicate_and_conflicting_paths(self):
        self.reject(module(options=options) for options in (
            "environment.systemPackages = [pkgs.a];",
            "environment = {systemPackages = [pkgs.b];};",
            "environment = false;", "environment.systemPackages.name = true;",
            "a.b = true; a.b = false;", "a = {b = false;}; a.b = true;",
            "a.b = false; a = {b = true;};", "a = {x = true;}; a = {y = true;};",
            "a = true; a.b = false;", "a.b.c = true; a.b = false;"))

    def test_reject_expressions_and_malformed_settings(self):
        interpolation = "$" + "{builtins.readFile ./do-not-disclose}"
        self.reject(module(options=options) for options in (
            'imports = [./do-not-disclose];', 'imports = "do-not-disclose";', 'config.flag = false;',
            'let foo = true; in foo;', 'value = builtins.trace "do-not-disclose" true;',
            'value = import ./do-not-disclose;', 'value = "unterminated do-not-disclose;',
            'value = "do-not-disclose\\"";', 'value = "do-not-disclose\n";',
            'value = "' + interpolation + '";', 'value.' + interpolation + ' = true;',
            'value = if true then false else true;', 'value = pkgs.secret;', 'value = true',
            'value = lib.mkForce true;', 'value = {};', 'inherit (pkgs) zeta;'))
        self.reject([module(options="value = lib.mkDefault true;", arguments="pkgs, ..."),
                     module() + " // {}", module() + " /* unclosed",
                     module().replace("pkgs;", "pkgs;\r"), module() + "#\0",
                     '{pkgs,...}: { a = "do-not-disclose"; }',
                     module(arguments="lib, ..."), module(arguments="pkgs, pkgs, ..."),
                     module(arguments="secret, pkgs, ..."), module(arguments="pkgs ? null, ..."),
                     None, 7, b"not UTF-8 input", "\ud800", ""])

    def test_positions_without_source_fragments(self):
        with self.assertRaisesRegex(ValueError, r"^2:3:") as error:
            inspect("{ pkgs, ... }: {\n  @do-not-disclose;\n}")
        self.assertNotIn("do-not-disclose", str(error.exception))

    def test_bounded_input_and_identifier_count(self):
        names = [f"tool{i}" for i in range(MAX_PACKAGES)]
        full = "with pkgs; [ " + " ".join(names) + " ]"
        self.assertEqual(inspect(module(full)), (tuple(names), ()))
        self.assertEqual(inspect(module("[pkgs." + "a" * 128 + "]")), (("a" * 128,), ()))
        text = module()
        self.assertTrue(inspect(text.ljust(MAX_BYTES)))
        self.reject([text.ljust(MAX_BYTES + 1), text + "#" + "я" * (MAX_BYTES // 2),
                     module(full[:-1] + "extra ]"), module("[pkgs." + "a" * 129 + "]")])

    def test_bounded_paths_and_nested_groups(self):
        def group(n):
            return "a = {" * (n - 1) + "b = true;" + "};" * (n - 1)
        self.assertEqual(len(inspect(module(options=group(MAX_DEPTH)))[1]), 1)
        many = "".join(f"a{i}=true;" for i in range(MAX_BINDINGS - 1))
        self.assertEqual(len(inspect(module(options=many))[1]), MAX_BINDINGS - 1)
        self.reject([module(options=many + "b=true;"), module(options=group(MAX_DEPTH + 1)),
                     module(options="a." * MAX_DEPTH + "flag=true;"),
                     module(options="a = {" * 10000)])


if __name__ == "__main__":
    unittest.main()
