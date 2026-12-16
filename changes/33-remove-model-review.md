- Removed the unused `[corrections] model_review` and `review_model` settings, and the function
  behind them. Nothing called it, so setting either has never had any effect. No behaviour change.
- A config file that still names them loads and ignores them, which is tested — nobody edits a
  config to delete a line they were once told to add.
