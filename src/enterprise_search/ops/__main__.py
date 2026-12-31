"""Server maintenance: python -m enterprise_search.ops <reset-mfa USERNAME | verify-audit>"""
import sys


def main(argv: list[str]) -> int:
    from enterprise_search.api.wiring import build_container
    from enterprise_search.settings.config import get_settings

    if len(argv) == 2 and argv[0] == "reset-mfa":
        build_container(get_settings()).auth.reset_mfa(argv[1])
        print(f"{argv[1]} will set up a new authenticator at the next sign-in.")
        return 0
    if argv == ["verify-audit"]:
        bad = build_container(get_settings()).audit.verify_chain()
        print("The audit log is intact." if bad is None else f"The audit log was altered at or before entry {bad}.")
        return int(bad is not None)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
