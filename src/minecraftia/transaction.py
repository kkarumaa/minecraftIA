"""One bounded action between an authorization and an effect check."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Outcome:
    status: str
    value: object = None
    error: BaseException | None = None


def transact(authorize, execute, confirm):
    try:
        prepared = authorize()
    except (Exception, KeyboardInterrupt) as exc:
        return Outcome("refused", error=exc)
    try:
        receipt = execute(prepared)
        return Outcome("confirmed", confirm(prepared, receipt))
    except (Exception, KeyboardInterrupt) as exc:
        return Outcome("uncertain", error=exc)
