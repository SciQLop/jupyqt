from __future__ import annotations


def test_create_shell_returns_interactive_shell(shell):
    from IPython.core.interactiveshell import InteractiveShell

    assert isinstance(shell, InteractiveShell)


def test_shell_can_execute_code(shell):
    shell.run_cell("x = 42")
    assert shell.user_ns["x"] == 42


def test_shell_push_variables(shell):
    shell.push({"my_var": 123})
    shell.run_cell("out = my_var + 1")
    assert shell.user_ns["out"] == 124
