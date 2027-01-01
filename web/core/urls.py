from django.contrib.auth import views as auth_views
from django.urls import path
from django.views.generic import TemplateView

from . import class_views, contest_views, teacher_views, views

urlpatterns = [
    path("", views.problem_list, name="problem_list"),
    path("problems/<slug:code>/", views.problem_detail, name="problem_detail"),
    path("problems/<slug:code>/submit/", views.submit, name="submit"),
    path("problems/<slug:code>/draft/", views.save_draft, name="save_draft"),
    path("problems/<slug:code>/run/", views.run_code, name="run_code"),
    path("problems/<slug:code>/statement/<slug:language>.pdf",
         views.problem_statement_pdf, name="problem_statement_pdf"),

    path("problems/<slug:code>/images/<str:name>", views.problem_image, name="problem_image"),

    path("contests/", contest_views.contest_list, name="contest_list"),
    path("contests/<slug:slug>/", contest_views.contest_detail, name="contest_detail"),
    path("contests/<slug:slug>/register/", contest_views.contest_register,
         name="contest_register"),
    path("contests/<slug:slug>/scoreboard/", contest_views.contest_scoreboard,
         name="contest_scoreboard"),
    path("contests/<slug:slug>/clock/", contest_views.contest_clock, name="contest_clock"),
    path("contests/<slug:slug>/<str:label>/", contest_views.contest_problem,
         name="contest_problem"),
    path("contests/<slug:slug>/<str:label>/submit/", contest_views.contest_submit,
         name="contest_submit"),
    path("contests/<slug:slug>/<str:label>/draft/", contest_views.contest_save_draft,
         name="contest_save_draft"),
    path("contests/<slug:slug>/<str:label>/run/", contest_views.contest_run_code,
         name="contest_run_code"),
    path("contests/<slug:slug>/<str:label>/statement/<slug:language>.pdf",
         contest_views.contest_statement_pdf, name="contest_statement_pdf"),

    path("runs/<int:pk>/", views.run_status, name="run_status"),

    path("submissions/", views.submission_list, name="submission_list"),
    path("submissions/<int:pk>/", views.submission_detail, name="submission_detail"),
    path("submissions/<int:pk>/status/", views.submission_status, name="submission_status"),

    path("classes/", class_views.my_classes, name="my_classes"),
    path("classes/<int:pk>/", class_views.class_detail, name="class_detail"),

    path("teacher/", teacher_views.task_list, name="task_list"),
    path("teacher/guide/", teacher_views.guide, name="teacher_guide"),
    path("teacher/preview/", teacher_views.preview, name="statement_preview"),
    path("teacher/teachers/", teacher_views.people, name="teacher_people"),
    path("teacher/invite/<str:token>/", teacher_views.accept_invite, name="teacher_invite"),
    path("teacher/tasks/new/", teacher_views.task_edit, name="task_new"),
    path("teacher/tasks/upload/", teacher_views.task_upload, name="task_upload"),
    path("teacher/tasks/bulk/", teacher_views.bulk_upload, name="bulk_upload"),
    path("teacher/tasks/<slug:code>/", teacher_views.task_home, name="task_home"),
    path("teacher/tasks/<slug:code>/edit/", teacher_views.task_edit, name="task_edit"),
    path("teacher/tasks/<slug:code>/tests/", teacher_views.task_tests, name="task_tests"),
    path("teacher/tasks/<slug:code>/action/", teacher_views.task_action, name="task_action"),
    path("teacher/classes/", class_views.class_list, name="class_list"),
    path("teacher/classes/<int:pk>/", class_views.class_manage, name="class_manage"),
    path("teacher/classes/<int:pk>/tasks/", class_views.class_tasks, name="class_tasks"),
    path("teacher/classes/<int:pk>/action/", class_views.class_action, name="class_action"),
    path("teacher/classes/<int:pk>/results.xlsx", class_views.class_export,
         name="class_export"),

    path("accounts/register/", views.register, name="register"),
    path("accounts/login/", auth_views.LoginView.as_view(), name="login"),
    path("accounts/password/", views.ChangePasswordView.as_view(), name="change_password"),
    path("accounts/forgot/",
         TemplateView.as_view(template_name="registration/forgot_password.html"),
         name="forgot_password"),
    path("accounts/reset/<uidb64>/<token>/", views.SetPasswordView.as_view(),
         name="password_reset_confirm"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
]
