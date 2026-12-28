from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("testing_center", "0001_initial")]
    operations = [
        migrations.RunSQL("""
            INSERT INTO testing_center_gate (id, opened, generation) VALUES (1, FALSE, 1);
            CREATE FUNCTION md14_guard_history() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'Testing history is append-only';
            END $$;
            CREATE TRIGGER md14_history BEFORE UPDATE OR DELETE OR TRUNCATE
            ON testing_center_event FOR EACH STATEMENT EXECUTE FUNCTION md14_guard_history();
        """)
    ]
