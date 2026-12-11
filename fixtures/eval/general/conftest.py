"""pytest settings for WP5-H's tests in this folder (the root pyproject is not WP5-H's file)."""


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: runs the real compiler, kernel or prep pipeline (seconds to minutes)")
