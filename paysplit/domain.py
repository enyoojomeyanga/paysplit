"""Pure financial rules, independent of storage and payment providers."""
from dataclasses import dataclass
from datetime import date
from calendar import monthrange
import re

MAX_MINOR = 10**14  # provisional per-transaction sandbox ceiling, not a provider limit

class DomainError(ValueError):
    pass


def minor(value: int, *, zero: bool = False) -> int:
    if type(value) is not int or not (0 if zero else 1) <= value <= MAX_MINOR:
        raise DomainError('INVALID_MINOR_AMOUNT')
    return value


def parse_ngn(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,2})?', value):
        raise DomainError('INVALID_NGN_AMOUNT')
    whole, _, fraction = value.partition('.')
    return minor(int(whole)*100 + int(fraction.ljust(2, '0')))


def expected_date(day: int, today: date) -> date:
    if type(day) is not int or not 1 <= day <= 31:
        raise DomainError('INVALID_SALARY_DAY')
    y, m = today.year, today.month
    result = date(y, m, min(day, monthrange(y,m)[1]))
    if result < today:
        y, m = (y+1,1) if m == 12 else (y,m+1)
        result = date(y,m,min(day,monthrange(y,m)[1]))
    return result

@dataclass(frozen=True)
class Rule:
    id: str
    destination: str
    kind: str
    method: str
    value: int
    priority: int
    creation_order: int
    active: bool = True

    def __post_init__(self):
        if not isinstance(self.id,str) or not self.id or not isinstance(self.destination,str) or not self.destination:
            raise DomainError('INVALID_RULE_ID')
        if self.kind not in ('wallet','beneficiary') or self.method not in ('fixed','percentage'):
            raise DomainError('INVALID_RULE_TYPE')
        if type(self.priority) is not int or not 1 <= self.priority <= 10:
            raise DomainError('INVALID_PRIORITY')
        if type(self.creation_order) is not int or self.creation_order < 1 or type(self.active) is not bool:
            raise DomainError('INVALID_RULE_ORDER')
        if self.method == 'fixed':
            minor(self.value)
        elif type(self.value) is not int or not 1 <= self.value <= 10000:
            raise DomainError('INVALID_BASIS_POINTS')

    def requested(self, salary_minor: int) -> int:
        minor(salary_minor)
        return self.value if self.method == 'fixed' else salary_minor*self.value//10000


def ordered_rules(rules):
    seen = set()
    ids = set()
    for rule in rules:
        key = (rule.kind, rule.destination)
        if key in seen or rule.id in ids:
            raise DomainError('DUPLICATE_RULE')
        seen.add(key); ids.add(rule.id)
    return sorted((r for r in rules if r.active),key=lambda r:(r.priority,r.creation_order,r.id))


def preview(salary_minor: int, available_minor: int, rules):
    """Optimistic preview only: assumes funded instructions succeed, excludes fees."""
    minor(salary_minor); minor(available_minor,zero=True)
    if available_minor > salary_minor:
        raise DomainError('AVAILABLE_EXCEEDS_SOURCE')
    remaining = available_minor
    rows = []
    for rule in ordered_rules(list(rules)):
        requested = rule.requested(salary_minor)
        status = 'skipped_zero' if requested == 0 else 'planned' if requested <= remaining else 'skipped_insufficient'
        amount = requested if status == 'planned' else 0
        rows.append(dict(rule_id=rule.id,requested_minor=requested,available_before_minor=remaining,allocated_minor=amount,status=status))
        remaining -= amount
    return {'rows':rows,'remaining_minor':remaining}
