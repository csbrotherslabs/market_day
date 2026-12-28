from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("testing_center", "0004_campaign_defect_assignment_change_observation_and_more")]
    operations = [
        migrations.RunSQL(f"""
          CREATE TRIGGER md14_results BEFORE UPDATE OR DELETE OR TRUNCATE
          ON testing_center_{table} FOR EACH STATEMENT EXECUTE FUNCTION md14_guard_history()
        """, f"DROP TRIGGER md14_results ON testing_center_{table}")
        for table in ("observation", "change")
    ]
