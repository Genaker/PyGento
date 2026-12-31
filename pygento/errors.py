class NotAnswered(Exception):
    """PyGento does not know how Magento would answer this. It says so instead of giving a wrong answer."""


class SearchTextNotAnswered(NotAnswered):
    """The visitor can look for other words."""
