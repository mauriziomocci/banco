from django.db import migrations, models

import workbench.models


class Migration(migrations.Migration):
    """In two steps. In one, Django would ask for a mark once and give it to every task there is:
    their Compose projects would change name, and their volumes be left behind."""

    dependencies = [
        ("workbench", "0011_effort_of_a_task"),
    ]

    operations = [
        migrations.AddField(
            model_name="task",
            name="docker_mark",
            field=models.CharField(blank=True, default="", editable=False, max_length=8),
        ),
        migrations.AlterField(
            model_name="task",
            name="docker_mark",
            field=models.CharField(
                blank=True, default=workbench.models.new_mark, editable=False, max_length=8
            ),
        ),
    ]
