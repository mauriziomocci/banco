from django.db import migrations


def create_providers(apps, schema_editor):
    Provider = apps.get_model("workbench", "Provider")
    Provider.objects.create(name="Claude subscription", kind="subscription", is_default=True)
    Provider.objects.create(
        name="LM Studio", kind="openai", base_url="http://localhost:1234/v1", context_tokens=32_000
    )


class Migration(migrations.Migration):
    dependencies = [("workbench", "0001_initial")]
    operations = [migrations.RunPython(create_providers, migrations.RunPython.noop)]
