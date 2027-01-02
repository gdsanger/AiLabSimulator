from django.urls import path

from . import views

urlpatterns = [
    path("", views.experiment_list, name="experiment_list"),
    path("versuche/neu/", views.edit, {"kind": "experiment"}, name="experiment_new"),
    path("versuche/<int:pk>/", views.experiment_detail, name="experiment_detail"),
    path("versuche/<int:pk>/bearbeiten/", views.edit, {"kind": "experiment"}, name="experiment_edit"),
    path("versuche/<int:pk>/kopieren/", views.duplicate, {"kind": "experiment"}, name="experiment_copy"),
    path("versuche/<int:pk>/loeschen/", views.delete, {"kind": "experiment"}, name="experiment_delete"),
    path("versuche/<int:pk>/starten/", views.start, name="experiment_start"),
    path("agenten/", views.agent_list, name="agent_list"),
    path("agenten/neu/", views.edit, {"kind": "agent"}, name="agent_new"),
    path("agenten/<int:pk>/", views.edit, {"kind": "agent"}, name="agent_edit"),
    path("agenten/<int:pk>/kopieren/", views.duplicate, {"kind": "agent"}, name="agent_copy"),
    path("agenten/<int:pk>/loeschen/", views.delete, {"kind": "agent"}, name="agent_delete"),
    path("aufgaben/", views.task_list, name="task_list"),
    path("aufgaben/neu/", views.edit, {"kind": "task"}, name="task_new"),
    path("aufgaben/<int:pk>/", views.edit, {"kind": "task"}, name="task_edit"),
    path("aufgaben/<int:pk>/kopieren/", views.duplicate, {"kind": "task"}, name="task_copy"),
    path("aufgaben/<int:pk>/loeschen/", views.delete, {"kind": "task"}, name="task_delete"),
    path("modelle/", views.models, name="models"),
    path("laeufe/<int:pk>/", views.run_detail, name="run_detail"),
    path("laeufe/<int:pk>/stand/", views.run_state, name="run_state"),
    path("laeufe/<int:pk>/ereignisse/", views.run_events, name="run_events"),
    path("laeufe/<int:pk>/stoppen/", views.run_stop, name="run_stop"),
    path("laeufe/<int:pk>/nachricht/", views.run_message, name="run_message"),
    path("laeufe/<int:pk>/loeschen/", views.delete, {"kind": "run"}, name="run_delete"),
    path("laeufe/<int:pk>/protokoll.md", views.run_markdown, name="run_markdown"),
]
