"""S2G (Script to GUI): run any Python tool without the terminal."""
import warnings as _warnings

__version__ = "0.11.0"

# S2G reads lots of other people's code. Old scripts trigger SyntaxWarnings ("\." is an invalid
# escape sequence) when parsed; those are the script's business, not something to print at the user.
# Scripts S2G runs are separate processes, so their own warnings are untouched.
_warnings.filterwarnings("ignore", category=SyntaxWarning)
