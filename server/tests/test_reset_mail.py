import os
import smtplib
import ssl
import unittest
from unittest.mock import patch

from alken_api.reset_mail import smtp_sender

CONFIG = {
    "ALKEN_WEB_ORIGIN": "https://app.example.com/",
    "ALKEN_SMTP_HOST": "smtp.example.com",
    "ALKEN_SMTP_FROM": "accounts@example.com",
    "ALKEN_SMTP_USER": "service",
    "ALKEN_SMTP_PASSWORD": "test-password",
}


class ResetMail(unittest.TestCase):
    def test_authenticated_transport_and_trusted_url(self):
        for port in ("465", "587"):
            with (
                self.subTest(port=port),
                patch.dict(os.environ, CONFIG | {"ALKEN_SMTP_PORT": port}, clear=True),
                patch.object(smtplib, "SMTP_SSL") as implicit,
                patch.object(smtplib, "SMTP") as explicit,
            ):
                sender = smtp_sender()
                token = "x" * 43
                sender("recipient@example.com", token)
                if port == "465":
                    explicit.assert_not_called()
                    context = implicit.call_args.kwargs["context"]
                    connection = implicit.return_value.__enter__.return_value
                    connection.starttls.assert_not_called()
                else:
                    implicit.assert_not_called()
                    connection = explicit.return_value.__enter__.return_value
                    context = connection.starttls.call_args.kwargs["context"]
                    self.assertEqual(connection.method_calls[0][0], "starttls")
                self.assertTrue(context.check_hostname)
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                connection.login.assert_called_once_with("service", "test-password")
                message = connection.send_message.call_args.args[0]
                self.assertIn(
                    "https://app.example.com/recover?action=reset#token=" + token,
                    message.get_content(),
                )
                self.assertEqual(message["To"], "recipient@example.com")
                self.assertNotIn(token, str(message.items()))
                self.assertEqual(
                    connection.send_message.call_args.kwargs,
                    {"from_addr": "accounts@example.com", "to_addrs": ["recipient@example.com"]},
                )

    def test_transport_fails_closed_without_tls(self):
        with (
            patch.dict(os.environ, CONFIG, clear=True),
            patch.object(smtplib, "SMTP") as explicit,
        ):
            connection = explicit.return_value.__enter__.return_value
            connection.starttls.side_effect = smtplib.SMTPNotSupportedError()
            with self.assertRaises(smtplib.SMTPNotSupportedError):
                smtp_sender()("recipient@example.com", "x" * 43)
            connection.login.assert_not_called()
            connection.send_message.assert_not_called()

    def test_missing_settings_and_untrusted_origins_disable_delivery(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(smtp_sender())
        for change in (
            {"ALKEN_SMTP_USER": ""},
            {"ALKEN_SMTP_FROM": "invalid"},
            {"ALKEN_SMTP_PORT": "broken"},
            {"ALKEN_WEB_ORIGIN": "http://app.example.com"},
            {"ALKEN_WEB_ORIGIN": "https://app.example.com@elsewhere.test"},
            {"ALKEN_WEB_ORIGIN": "https://app.example.com/path"},
            {"ALKEN_WEB_ORIGIN": "https://app.example.com/?redirect=elsewhere"},
            {"ALKEN_WEB_ORIGIN": "https://app.example.com/#fragment"},
        ):
            with (
                self.subTest(change=change),
                patch.dict(os.environ, CONFIG | change, clear=True),
                self.assertLogs("alken_api.reset_mail", "ERROR"),
            ):
                self.assertIsNone(smtp_sender())
