"""Add an atomic shared namespace without rewriting any historical account."""
from django.db import migrations, models
import django.db.models.deletion


CLAIMS = """
    SELECT id AS user_id, LOWER(TRIM(username)) AS key FROM auth_user
    UNION
    SELECT id, LOWER(TRIM(email)) FROM auth_user WHERE TRIM(email) <> ''
"""


def install_identity_index(apps, schema_editor):
    vendor = schema_editor.connection.vendor
    if vendor not in ("postgresql", "sqlite"):
        raise RuntimeError("Unsupported identity database")
    if vendor == "postgresql":
        # Prevent concurrent identity writes between preflight and trigger installation.
        schema_editor.execute("LOCK TABLE auth_user IN SHARE ROW EXCLUSIVE MODE")
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(f"""
            WITH claims AS ({CLAIMS}), conflicts AS (
                SELECT key FROM claims GROUP BY key HAVING COUNT(*) > 1
            )
            SELECT (SELECT COUNT(*) FROM conflicts),
                   (SELECT COUNT(*) FROM auth_user WHERE TRIM(username) = '')
        """)
        conflicts, blank_names = cursor.fetchone()
    if conflicts or blank_names:
        raise RuntimeError(
            f"Identity migration blocked: {conflicts} conflicting keys, "
            f"{blank_names} blank usernames. Run check_identity_integrity and resolve "
            "locally; no accounts have been changed."
        )
    schema_editor.execute(f"INSERT INTO core_app_identitykey (user_id, key) {CLAIMS}")
    if vendor == "postgresql":
        schema_editor.execute("""
            CREATE FUNCTION md2_sync_identity_keys() RETURNS trigger AS $$
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    DELETE FROM core_app_identitykey WHERE user_id = OLD.id;
                    RETURN OLD;
                END IF;
                IF TG_OP = 'UPDATE' THEN
                    IF NEW.username IS NOT DISTINCT FROM OLD.username
                       AND NEW.email IS NOT DISTINCT FROM OLD.email THEN
                        RETURN NEW;
                    END IF;
                    DELETE FROM core_app_identitykey WHERE user_id = OLD.id;
                END IF;
                IF TRIM(NEW.username) = '' THEN
                    RAISE EXCEPTION 'Blank identity username' USING ERRCODE = '23514';
                END IF;
                INSERT INTO core_app_identitykey (user_id, key)
                    SELECT NEW.id, candidate FROM (
                        SELECT LOWER(TRIM(NEW.username)) AS candidate
                        UNION
                        SELECT LOWER(TRIM(NEW.email)) WHERE TRIM(NEW.email) <> ''
                    ) keys ORDER BY candidate;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
        """)
        schema_editor.execute("""
            CREATE TRIGGER md2_identity_insert_update
            AFTER INSERT OR UPDATE OF username, email ON auth_user
            FOR EACH ROW EXECUTE FUNCTION md2_sync_identity_keys()
        """)
        schema_editor.execute("""
            CREATE TRIGGER md2_identity_delete BEFORE DELETE ON auth_user
            FOR EACH ROW EXECUTE FUNCTION md2_sync_identity_keys()
        """)
    else:
        for event, condition in (
            ("INSERT", ""),
            ("UPDATE OF username, email", "WHEN NEW.username IS NOT OLD.username OR NEW.email IS NOT OLD.email"),
        ):
            suffix = "insert" if event == "INSERT" else "update"
            remove_old = "DELETE FROM core_app_identitykey WHERE user_id = OLD.id;" if suffix == "update" else ""
            schema_editor.execute(f"""
                CREATE TRIGGER md2_identity_{suffix} AFTER {event} ON auth_user
                {condition}
                BEGIN
                    SELECT CASE WHEN TRIM(NEW.username) = ''
                        THEN RAISE(ABORT, 'Blank identity username') END;
                    SELECT CASE WHEN EXISTS (
                        SELECT 1 FROM core_app_identitykey
                        WHERE user_id <> NEW.id AND (
                            key = LOWER(TRIM(NEW.username)) OR
                            (TRIM(NEW.email) <> '' AND key = LOWER(TRIM(NEW.email)))
                        )
                    ) THEN RAISE(ABORT, 'Identity key already claimed') END;
                    {remove_old}
                    INSERT INTO core_app_identitykey (user_id, key)
                        SELECT NEW.id, LOWER(TRIM(NEW.username))
                        UNION
                        SELECT NEW.id, LOWER(TRIM(NEW.email)) WHERE TRIM(NEW.email) <> '';
                END
            """)
        schema_editor.execute("""
            CREATE TRIGGER md2_identity_delete BEFORE DELETE ON auth_user
            BEGIN DELETE FROM core_app_identitykey WHERE user_id = OLD.id; END
        """)


def remove_identity_index(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP TRIGGER md2_identity_insert_update ON auth_user")
        schema_editor.execute("DROP TRIGGER md2_identity_delete ON auth_user")
        schema_editor.execute("DROP FUNCTION md2_sync_identity_keys()")
    else:
        for suffix in ("insert", "update", "delete"):
            schema_editor.execute(f"DROP TRIGGER md2_identity_{suffix}")


class Migration(migrations.Migration):
    dependencies = [("core_app", "0014_driver_workspace")]
    operations = [
        migrations.CreateModel(
            name="IdentityKey",
            fields=[
                ("key", models.CharField(max_length=254, primary_key=True, serialize=False)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="auth.user")),
            ],
        ),
        migrations.RunPython(install_identity_index, remove_identity_index),
    ]
