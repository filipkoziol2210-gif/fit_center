from django.urls import path

from . import views
from . import diet_views
from . import diet_macro_views
from . import training_views
from . import admin_views

urlpatterns = [
    path("api/csrf/", views.api_csrf, name="api_csrf"),
    path("api/session/", views.api_session, name="api_session"),
    path("api/users/", views.api_users, name="api_users"),
    path("api/register/", views.api_register, name="api_register"),
    path("api/login/", views.api_login, name="api_login"),
    path("api/google-login/", views.api_google_login, name="api_google_login"),
    path("api/logout/", views.api_logout, name="api_logout"),
    path("api/profile/", views.api_profile, name="api_profile"),
    path("api/body-measurements/", views.api_body_measurements, name="api_body_measurements"),
    path("api/workouts/", training_views.api_workouts, name="api_workouts"),
    path("api/workout-sets/", training_views.api_workout_sets, name="api_workout_sets"),
    path("api/exercises/", training_views.api_exercises, name="api_exercises"),
    path("api/routines/", training_views.api_routines, name="api_routines"),
    path("api/admin/dashboard/", admin_views.api_admin_dashboard, name="api_admin_dashboard"),
    path("api/admin/users/", admin_views.api_admin_users, name="api_admin_users"),
    path("api/admin/exercises/", admin_views.api_admin_exercises, name="api_admin_exercises"),
    path("api/admin/foods/", admin_views.api_admin_foods, name="api_admin_foods"),
    path("api/admin/logs/", admin_views.api_admin_logs, name="api_admin_logs"),
    path("api/admin/health/", admin_views.api_admin_health, name="api_admin_health"),
    path("api/foods/", diet_views.api_foods, name="api_foods"),
    path("api/calories/", diet_views.api_calories, name="api_calories"),
    path("api/meals/", diet_views.api_meals, name="api_meals"),
    path("api/macros/", diet_macro_views.api_macros, name="api_macros"),
]
