"""The new work never imports, runs or modifies the thesis code (``src/``, ``scripts/``).

Static check on every Python file of ``generalization/``: no import of the thesis
package, no ``sys.path`` entry pointing outside this folder, no execution of a file
loaded by path, no subprocess call into the old scripts. Reading the old campaign's
*results* as data (the parity study) is allowed; running its code is not.
"""
import ast
from pathlib import Path
import unittest

GEN = Path(__file__).resolve().parents[1]
FORBIDDEN_MODULES = ('autonomous_llm_planning',)
FORBIDDEN_TEXT = ("'src'", '"src"', "/src", "scripts/with_lab_keychain", "spec_from_file_location", "exec_module",
                  "runpy")


def python_files():
    return [p for p in GEN.rglob('*.py') if '__pycache__' not in p.parts and p.name != 'test_separation.py']


class SeparationTests(unittest.TestCase):
    def test_no_import_of_the_thesis_package(self):
        offenders = []
        for path in python_files():
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
                offenders += [f'{path.relative_to(GEN)}: {n}' for n in names if n.split('.')[0] in FORBIDDEN_MODULES]
        self.assertEqual(offenders, [])

    def test_no_path_or_execution_bridge_to_old_code(self):
        offenders = []
        for path in python_files():
            code = '\n'.join(line for line in path.read_text(encoding='utf-8').splitlines()
                             if not line.lstrip().startswith('#'))
            body = ast.get_docstring(ast.parse(code)) or ''
            code = code.replace(body, '')
            offenders += [f'{path.relative_to(GEN)}: {t}' for t in FORBIDDEN_TEXT if t in code]
        self.assertEqual(offenders, [])

    def test_sys_path_entries_stay_inside_generalization(self):
        offenders = []
        for path in python_files():
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'insert'
                        and 'sys.path' in ast.unparse(node.func.value)):
                    arg = ast.unparse(node.args[1])
                    if 'ROOT' in arg or 'parents[2]' in arg:
                        offenders.append(f'{path.relative_to(GEN)}: {arg}')
        self.assertEqual(offenders, [])


if __name__ == '__main__':
    unittest.main()
