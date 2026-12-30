"""Tests of the package itself."""

import homebotmanager


def test_package_describes_itself():
    """The package can be imported and says what it is."""
    assert homebotmanager.__doc__ == "Local gateway between the Android app and the bots on one PC."
