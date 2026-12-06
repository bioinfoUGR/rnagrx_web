from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("", include("core.urls")),
    path("misra/", include("misra.urls")),
    path("srnatoolbox/", include("srnatoolbox.urls")),
    path("jobs/", include("jobs.urls")),
    # Database download API for srnatoolbox_py (`populate --download`); the address is built into the package.
    path("toolbox/populate/", include("populate.urls")),
    path("admin/", admin.site.urls),
]
