"""Download API for the sRNAtoolbox database (`srnatoolbox populate --download`).

Mounted at toolbox/populate/ because srnatoolbox_py has that address built in
(POPULATE_SERVER_URL in srnatoolbox/core/defaults/defaults_helper.py); keep the paths stable.
"""
from django.urls import path

from . import views

app_name = "populate"

urlpatterns = [
    path("species/", views.species, name="species"),
    path("species/list/", views.species_list, name="species_list"),
    path("common/", views.common, name="common"),
    path("manifest/info/", views.manifest_info, name="manifest_info"),
    path("file/<path:tag>", views.download_file, name="file"),
]
