"""Clean-up of a model's answer before it is validated, stored and shown (pure functions).

Small models often copy the passage headers ("[1] (file.pdf, /file.pdf)") into the answer and write commands as plain
lines. This turns a header into a citation of that passage and puts command lines in a fenced code block, with their
citation markers after the block so they still count.
"""
import re

_HEADER = re.compile(r"^\s*(?:passage\s*)?\[(\d{1,6})\]\s*(?:\([^)]*\)|source:\s*.*|from\s+.+?:)\s*:?\s*$", re.I)
_MARKS_AT_END = re.compile(r"((?:\s?\[\d{1,6}(?:, ?\d{1,6})*\]){1,20})\s?$")
_MAX_LINE = 2000  # a longer line is never a command or a header, and is left alone
_FENCE = re.compile(r"^\s*(```|~~~)")
_PROMPT = re.compile(r"^\s*(?:\$|#|\[[^\]]*\][$#])\s+")
_COMMANDS = (
    "openstack", "kubectl", "system", "sudo", "ls", "cd", "cat", "grep", "find", "docker", "helm", "source", "dcmanager",
    "sw-manager", "fm", "ssh", "scp", "apt", "apt-get", "dnf", "yum", "systemctl", "journalctl", "cp", "mv", "rm",
    "mkdir", "chmod", "chown", "tar", "curl", "wget", "ip", "ping", "ps", "top", "df", "du", "free", "uname",
    "hostnamectl", "ansible-playbook", "export", "echo", "tail", "head", "less", "nano", "vi", "vim", "git", "pip",
    "python", "python3", "virsh", "nova", "neutron", "cinder", "glance", "swift", "heat", "keystone", "ceph",
)
_COMMAND = re.compile("^(?:" + "|".join(re.escape(c) for c in _COMMANDS) + r")(?:\s|$)")


def _is_command(line: str) -> bool:
    if len(line) > _MAX_LINE:
        return False
    s = _PROMPT.sub("", line.strip()).strip("`").strip()
    s = _MARKS_AT_END.sub("", s).strip()
    if not s or not _COMMAND.match(s) or len(s) > 300:
        return False
    words = s.split()
    # "ls lists files." is prose; "ls -al" is a command. Prose ends in a full stop after a word.
    return not (len(words) > 4 and s.endswith(".") and not s.endswith(".."))


def _headers_to_citations(lines: list[str]) -> list[str]:
    out: list[str] = []
    current: int | None = None
    section: list[str] = []

    def flush() -> None:
        nonlocal section
        if current is not None and section and not any(f"[{current}]" in x for x in section):
            for i in range(len(section) - 1, -1, -1):  # cite the passage after the section's last text line
                if section[i].strip() and not _FENCE.match(section[i]):
                    section[i] = section[i].rstrip() + f" [{current}]"
                    break
        out.extend(section)
        section = []

    for line in lines:
        m = _HEADER.match(line) if len(line) <= _MAX_LINE else None
        if m:
            flush()
            current = int(m.group(1))
            continue
        section.append(line)
    flush()
    return out


def _fence_commands(lines: list[str]) -> list[str]:
    out: list[str] = []
    in_fence = False
    block: list[str] = []
    marks: list[str] = []

    def close() -> None:
        nonlocal block, marks
        if block:
            out.append("```bash")
            out.extend(block)
            out.append("```")
            if marks:
                uniq = list(dict.fromkeys(marks))
                out.append(("Sources: " if len(uniq) > 1 else "Source: ") + " ".join(uniq))
                out.append("")
        block, marks = [], []

    for line in lines:
        if _FENCE.match(line):
            close()
            in_fence = not in_fence
            out.append(line)
            continue
        if not in_fence and _is_command(line):
            text = line.strip().strip("`").strip()
            m = _MARKS_AT_END.search(text)
            if m:
                marks += re.findall(r"\[\d+(?:\s*,\s*\d+)*\]", m.group(1))
                text = text[: m.start()].rstrip()
            block.append(_PROMPT.sub("", text) if text.startswith("$ ") else text)
            continue
        if block and not line.strip():
            continue  # a blank line between commands keeps them in one block
        close()
        out.append(line)
    close()
    return out


def tidy_answer(text: str) -> str:
    lines = _fence_commands(_headers_to_citations(text.replace("\r\n", "\n").split("\n")))
    tidy = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", tidy).strip()
