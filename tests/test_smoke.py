"""Checks that the project installs and both packages import."""

import host
import hr_mcp


def test_packages_import():
    assert hr_mcp.__version__ == "0.1.0"
    assert host.__version__ == "0.1.0"
