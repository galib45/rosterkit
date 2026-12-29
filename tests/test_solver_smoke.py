import os

import pytest

from constraint_solver import project, report
from constraint_solver.solver import Solver


@pytest.mark.slow
@pytest.mark.skipif(bool(os.environ.get("RS_SKIP_SLOW")), reason="RS_SKIP_SLOW set")
def test_template_solves_and_report_passes(sample_cfg):
    p = project.from_cfg(sample_cfg, "T")
    cfg = project.to_cfg(p, project.roster_ids(p)[0][0])  # solve what the app would load
    cfg["solver"] = {"time_limit": 20, "workers": 4}
    res = Solver().solve(cfg)
    assert res.roster, res.status
    failed = [(label, d) for status, label, d in report.check(cfg, res.roster) if status == report.FAIL]
    assert failed == []
