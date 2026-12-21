"""采集命令只读守卫：确保平台下发给设备的命令**只读**。

**为什么需要这道闸**：采集命令可以由用户在界面上自定义（不同厂商、不同
版本的设备查询命令并不统一）。若不加约束，一条 ``system-view`` /
``delete`` / ``save`` 就能通过"采集"通道改写设备配置——这是**运维系统
绝对不该有的能力**，一次误操作就可能中断生产网络。

**白名单原则**：只允许「查询类」命令。

- 允许：``display`` / ``show`` 开头的一族只读查询命令；
- 拒绝：配置类（``system-view`` / ``configure``）、保存类（``save`` /
  ``write`` / ``copy``）、删除类（``delete`` / ``reset`` / ``erase``）、
  重启类（``reboot`` / ``restart``）、回滚类（``rollback`` / ``undo``）、
  以及任何其他未列入白名单的命令。

**绕过手法的防御**：
- 命令中不得包含换行或分号——多条命令拼接 (``display x; system-view``)
  是最常见的绕过方式，这里直接拒绝；
- 管道（``|``）只允许出现在**输出过滤语法**上，且**每一段**都必须以
  ``include`` / ``exclude`` / ``begin`` / ``section`` 等过滤词开头。
  逐段校验（而不是全文搜一次）可避免
  ``display x | include foo | system-view`` 这类"一次合法 + 一次夹带"；
- 不做前缀模糊匹配——``displaysomething`` 这类自造命令不在白名单内；
- 匹配的是**第一个词**，因此 ``display interface | include shutdown`` 这类
  带过滤条件的合法查询命令不受影响（管道后的内容不参与动词判定）；
- 变更关键字按**词边界**匹配，且只在命令段（管道之前）内检查——
  既不会误杀 ``display saved-configuration`` 这条合法查询，
  也不会被 ``| include save`` 这类输出过滤条件误伤。
"""
from __future__ import annotations

import re

from app.core.errors import ConflictError

# 允许的只读动词（命令的第一个词）
_ALLOWED_VERBS: frozenset[str] = frozenset({
    "display",   # 华为 / 华三 / 锐捷 VRP
    "show",      # Cisco IOS / NX-OS
})

# 明确拒绝的动词——即使拼写变形也拒绝，用于给出更精确的错误提示
_DENIED_VERBS: frozenset[str] = frozenset({
    "system-view", "systemview", "sys",
    "configure", "conf",
    "save", "write", "copy", "commit", "rollback",
    "delete", "reset", "erase", "remove", "undo", "clear",
    "reboot", "restart", "reload", "shutdown",
    "format", "factory-reset", "init", "upgrade", "install",
    "startup", "boot", "download", "upload", "import", "export",
    "recover", "restore", "set", "default",
    "quit", "exit", "return", "end",
})

# 命令中禁止出现的分隔符（多条命令拼接 / 换行续行 / 重定向 / 注入）
# 注意：``|`` 不在此列表中——它由 _check_pipe_segments 单独严格校验。
_FORBIDDEN_CHARS: tuple[str, ...] = ("\n", "\r", ";", "&", "`", "$", ">", "<")

# 管道后允许出现的输出过滤词（华为 / H3C 用 ``| include``，Cisco 用 ``|``）
_PIPE_SEGMENT_RE = re.compile(
    r"^\s*(include|exclude|begin|section|grep|match|more|filter|count|total)\b",
    re.IGNORECASE,
)

# 变更动作关键字：按词边界匹配，只在命令段（管道之前）内检查
_MUTATION_KEYWORDS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsystem[\s-]*view\b", re.IGNORECASE), "system-view"),
    (re.compile(r"\bconfigure\s+terminal\b", re.IGNORECASE), "configure terminal"),
    (re.compile(r"\breset\b", re.IGNORECASE), "reset"),
    (re.compile(r"\bsave\b", re.IGNORECASE), "save"),
    (re.compile(r"\bdelete\b", re.IGNORECASE), "delete"),
)

_FIRST_WORD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*")


def _first_word(command: str) -> str:
    match = _FIRST_WORD_RE.match(command)
    return match.group(0).lower() if match else ""


def _reject(reason: str, command: str) -> None:
    preview = command.strip()[:60]
    raise ConflictError(
        f"采集只允许执行只读查询命令（display / show 开头），{reason}：{preview}"
    )


def _check_pipe_segments(text: str) -> list[str]:
    """校验管道语法并返回按 ``|`` 拆分的各段。

    每段（第一段之外）都必须以输出过滤词开头，否则视为夹带命令。
    """
    segments = text.split("|")
    for segment in segments[1:]:
        if not _PIPE_SEGMENT_RE.match(segment):
            _reject(
                "管道后只允许输出过滤语法（如 | include / | exclude / | begin）",
                text,
            )
    return segments


def ensure_read_only_command(command: str | None, *, allow_empty: bool = True) -> str | None:
    """校验命令为只读查询命令；不合法时抛出 :class:`ConflictError`。

    返回规范化后的命令（去掉首尾空白）。``allow_empty`` 为 True 时空命令
    返回 None，由调用方决定使用默认命令。
    """
    if command is None:
        if allow_empty:
            return None
        raise ConflictError("采集命令不能为空")
    text = command.strip()
    if not text:
        if allow_empty:
            return None
        raise ConflictError("采集命令不能为空")

    # 1) 拒绝任何命令拼接 / 重定向 / 注入字符
    for char in _FORBIDDEN_CHARS:
        if char in text:
            _reject("命令中不得包含分隔符或重定向字符", text)

    # 2) 管道逐段校验（输出过滤语法）
    segments = _check_pipe_segments(text)

    # 3) 取第一个词判定动词
    verb = _first_word(segments[0])
    if not verb:
        _reject("无法识别命令", text)
    if verb in _DENIED_VERBS:
        _reject(f"命令「{verb}」会修改设备状态", text)
    if verb not in _ALLOWED_VERBS:
        _reject(f"命令「{verb}」不在只读白名单内", text)

    # 4) 命令段内不得出现变更动作关键字（词边界匹配）
    command_part = segments[0]
    for pattern, label in _MUTATION_KEYWORDS:
        if pattern.search(command_part):
            _reject(f"命令中包含变更动作「{label}」", text)

    return text


def is_read_only_command(command: str | None) -> bool:
    """判断命令是否为只读查询命令（不抛异常，供展示与排查使用）。"""
    try:
        ensure_read_only_command(command)
    except ConflictError:
        return False
    return True
