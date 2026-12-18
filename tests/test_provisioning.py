import unittest

import database.database as database


class ProvisioningTests(unittest.TestCase):
    def test_creates_business_owner_settings_and_schedules_atomically(self):
        result = database.create_business_with_owner(
            "Negocio Nuevo", "owner@example.com", "una-clave-segura"
        )
        connection = database.get_connection()
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM businesses WHERE id = ?", (result["business_id"],)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT role_id FROM business_users WHERE user_id = ?", (result["user_id"],)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM business_settings WHERE business_id = ?",
                    (result["business_id"],),
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM weekly_schedules WHERE business_id = ?",
                    (result["business_id"],),
                ).fetchone()[0],
                7,
            )
        finally:
            connection.close()

    def test_slug_se_hace_unico_y_email_duplicado_hace_rollback(self):
        first = database.create_business_with_owner(
            "Mi Negocio", "uno@example.com", "una-clave-segura"
        )
        second = database.create_business_with_owner(
            "Mi Negocio", "dos@example.com", "otra-clave-segura"
        )
        self.assertNotEqual(first["slug"], second["slug"])
        with self.assertRaises(Exception):
            database.create_business_with_owner("Tercero", "uno@example.com", "tercera-clave")
        connection = database.get_connection()
        try:
            self.assertIsNone(
                connection.execute("SELECT 1 FROM businesses WHERE slug = 'tercero'").fetchone()
            )
        finally:
            connection.close()

    def test_rechaza_emails_invalidos_antes_de_conectar(self):
        for email in (
            "sin-arroba",
            "a@@b.com",
            "a@b..com",
            "a@b",
            "a b@c.com",
            "a" * 250 + "@x.com",
        ):
            with self.subTest(email=email), self.assertRaises(ValueError):
                database.create_business_with_owner("Negocio", email, "una-clave-segura")


if __name__ == "__main__":
    unittest.main()
