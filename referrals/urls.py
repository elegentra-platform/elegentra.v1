from django.urls import path

from . import views

urlpatterns = [
    path("refer/", views.refer_home, name="refer_home"),
    path("r/<str:code>/", views.referral_link, name="referral_link"),
]
