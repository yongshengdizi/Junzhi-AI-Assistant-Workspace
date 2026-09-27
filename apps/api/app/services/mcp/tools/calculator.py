"""calculator 工具（V1 工具列表 §16，Level 1 低风险）。"""

from __future__ import annotations

import ast
import operator

from app.services.mcp.router import Tool

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval(node: ast.AST):
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant):  # 数字
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("仅支持数字")
    if isinstance(node, ast.BinOp):
        return _OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, ast.UnaryOp):
        return _OPS[type(node.op)](_safe_eval(node.operand))
    raise ValueError("不支持的表达式")


async def run_calculator(args: dict, ctx) -> dict:
    expr = str(args.get("expression", "")).strip()
    if not expr:
        return {"error": "缺少 expression 参数"}
    try:
        # 用 AST 白名单解析，禁止调用/变量，安全执行四则运算
        tree = ast.parse(expr, mode="eval")
        value = _safe_eval(tree)
        return {"expression": expr, "result": value}
    except Exception as e:  # noqa: BLE001
        return {"error": f"计算失败：{e}"}


TOOLS = [
    Tool(
        name="calculator",
        description="安全计算数学表达式（仅支持 + - * / ** % 与括号）。",
        level=1,
        parameters={
            "type": "object",
            "properties": {"expression": {"type": "string", "description": "数学表达式，如 (12+8)*3"}},
            "required": ["expression"],
        },
        handler=run_calculator,
    )
]
