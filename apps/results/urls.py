from django.urls import path

from apps.results.views import (
    ResultEntryView,
    ResultHomeView,
    ResultRankView,
    ZeroWinnerSchoolsView,
    ZeroWinnerSchoolView,
)

app_name = "results"

urlpatterns = [
    path("", ResultHomeView.as_view(), name="home"),
    path("no-winners/", ZeroWinnerSchoolsView.as_view(), name="no_winners"),
    path("no-winners/<int:institute_id>/", ZeroWinnerSchoolView.as_view(), name="no_winner_school"),
    path("<int:exam_id>/", ResultEntryView.as_view(), name="entry"),
    path("<int:exam_id>/ranks/", ResultRankView.as_view(), name="ranks"),
]
