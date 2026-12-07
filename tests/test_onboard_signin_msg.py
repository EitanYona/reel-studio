"""Signing in with another email while only the held account exists says "wrong email or password",
not "your studio isn't running"."""
import pytest

from studio.dashboard import auth
from studio.onboard import signin


def test_other_email_with_held_account_is_wrong_not_offline(tmp_path):
    auth.hold(tmp_path, "me@example.com", "x" * 12)
    gate = signin.Gate(tmp_path, lambda: None)
    with pytest.raises(signin.SignInError) as exc:
        gate.sign_in("someone@else.com", "y" * 12)
    assert exc.value.code == 401 and "wrong email or password" in str(exc.value)


def test_no_account_and_stopped_studio_is_offline(tmp_path):
    gate = signin.Gate(tmp_path, lambda: None)
    with pytest.raises(signin.SignInError) as exc:
        gate.sign_in("me@example.com", "x" * 12)
    assert exc.value.code == 503
