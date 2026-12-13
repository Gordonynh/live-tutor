"""The prep harness (docs/PREP-HARNESS.md): a model-written lesson in small, checked steps instead of one big request.
``LT_PREP_ENGINE=harness`` (or ``harness+fallback``) makes ``pipeline._prepare_streamed`` use ``write_harnessed``."""

from .budget import BudgetSpent, BudgetedModel, Meter, PrepBudget
from .pipeline import ENGINE, HarnessRun, write_harnessed

__all__ = ["ENGINE", "BudgetSpent", "BudgetedModel", "HarnessRun", "Meter", "PrepBudget", "write_harnessed"]
