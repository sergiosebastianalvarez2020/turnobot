"""Estimación local de complejidad de los módulos nuevos de A-15.9.

No sustituye el análisis de SonarCloud.
"""

import ast
from pathlib import Path

FILES = (
    "services/billing_notice_policy.py",
    "services/billing_notices.py",
    "services/billing_notice_delivery.py",
    "services/booking_eligibility.py",
    "routes/superadmin_billing_notices.py",
)


def complexity(node: ast.AST, nesting: int = 0) -> int:
    score = 0
    if isinstance(node, (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.IfExp)):
        score += 1 + nesting
        nesting += 1
    elif isinstance(node, ast.BoolOp):
        score += 1
    elif isinstance(node, ast.comprehension):
        score += 1 + nesting
    return score + sum(complexity(child, nesting) for child in ast.iter_child_nodes(node))


def main() -> int:
    exceeded = False
    for file in FILES:
        tree = ast.parse(Path(file).read_text(encoding="utf-8"))
        scores = [
            (complexity(node), node.name, node.lineno)
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        highest = max(scores, default=(0, "", 0))
        print(file, highest)
        exceeded |= highest[0] > 15
    return int(exceeded)


if __name__ == "__main__":
    raise SystemExit(main())
