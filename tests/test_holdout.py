from datetime import date

import pytest

from jev_quant_lab.data.storage import LocalStore
from jev_quant_lab.validation.splits import ResearchPartitions


def test_holdout_firewall():
    p = ResearchPartitions(
        discovery=(date(2024,1,1), date(2025,6,30)),
        validation=(date(2025,7,1), date(2025,12,31)),
        holdout=(date(2026,1,1), date(2026,12,31)),
    )
    with pytest.raises(PermissionError):
        p.assert_discovery_date(date(2026,5,1))


def test_discovery_and_jev_cannot_resolve_validation_or_final_holdout_paths(tmp_path):
    store = LocalStore(tmp_path)
    assert store.research_partition_path("discovery", caller="discovery").is_dir()
    with pytest.raises(PermissionError):
        store.research_partition_path("validation", caller="discovery")
    with pytest.raises(PermissionError):
        store.research_partition_path("final_holdout", caller="jev")
