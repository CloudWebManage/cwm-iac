import pytest

from docker.prometheus_nagios_checks_sender.main import has_check_state


def test_disk_threshold_per_device():
    expression = 'avail / size < .2'
    rows = {'device=/dev/sda2': {'size': 211247489024.0, 'avail': 188244938752.0}}
    assert has_check_state(rows, expression) is None

    rows['device=/dev/sdb1'] = {'size': 100.0, 'avail': 19.0}
    assert has_check_state(rows, expression) == expression


def test_missing_metric_is_reported_for_its_device():
    rows = {
        'device=/dev/sda2': {'size': 100.0, 'avail': 90.0},
        'device=/dev/sdb1': {'size': 200.0},
    }
    with pytest.raises(Exception, match='device=/dev/sdb1') as error:
        has_check_state(rows, 'avail / size < .2')
    assert isinstance(error.value.__cause__, NameError)
