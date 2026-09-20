from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class ResearchPartitions:
    discovery: tuple[date, date]
    validation: tuple[date, date]
    holdout: tuple[date, date]

    def assert_discovery_date(self, d: date):
        if self.holdout[0] <= d <= self.holdout[1]:
            raise PermissionError("Holdout firewall: discovery code may not access holdout rows")
