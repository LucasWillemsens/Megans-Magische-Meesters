"""
URL configuration for mysite project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.urls import path

from . import api_views
from . import dashboard_views
from . import idea_views
from . import report_views
from . import views

app_name = "MMM"
urlpatterns = [
    path("admin/", views.index, name="index"),

    path("dashboard/", dashboard_views.dashboard, name="dashboard"),
    path("dashboard/steering/", dashboard_views.saveSteering, name="saveSteering"),
    path("dashboard/idea/", dashboard_views.captureIdea, name="captureIdea"),
    path(
        "dashboard/candidate-text/",
        dashboard_views.saveCandidateText,
        name="saveCandidateText",
    ),
    path(
        "dashboard/candidate-accept/",
        dashboard_views.acceptCandidate,
        name="acceptCandidate",
    ),
    path(
        "dashboard/candidate-deny/",
        dashboard_views.denyCandidate,
        name="denyCandidate",
    ),
    path(
        "dashboard/planning-priority/",
        dashboard_views.togglePlanningPriority,
        name="togglePlanningPriority",
    ),
    path("dashboard/goal-order/", dashboard_views.saveGoalOrder, name="saveGoalOrder"),
    path("dashboard/delete-goals/", dashboard_views.deleteGoals, name="deleteGoals"),
    path("dashboard/create-goal/", dashboard_views.createGoal, name="createGoal"),
    path("dashboard/file/", dashboard_views.saveFile, name="saveFile"),
    path("dashboard/prompt/", dashboard_views.sendPrompt, name="sendPrompt"),
    path("dashboard/ask-critic/", dashboard_views.askCritic, name="askCritic"),
    path("dashboard/merge-pr/", dashboard_views.mergePullRequest, name="mergePullRequest"),
    path("dashboard/deploy/", dashboard_views.deployProduction, name="deployProduction"),
    path(
        "dashboard/session/<str:session_id>/",
        dashboard_views.sessionHistory,
        name="sessionHistory",
    ),

    path("", views.home, name="home"),
    path("title/", views.titlePage, name="titlePage"),
    path("play/", views.play, name="play"),
    path("deck/", views.deckPage, name="deckPage"),
    path("deck/team/", views.pickDeckTeam, name="pickDeckTeam"),
    path("deck/name/", views.renameDeckPlayer, name="renameDeckPlayer"),
    path("settings/", views.demoSettings, name="demoSettings"),
    path("settings/zoom/", views.toggleCardZoom, name="toggleCardZoom"),
    path("settings/hold/", views.setShortcutHold, name="setShortcutHold"),
    path("settings/specials/", views.toggleSpecialsAutochoose, name="toggleSpecialsAutochoose"),
    path("settings/sounds/", views.toggleSounds, name="toggleSounds"),
    path(
        "settings/user-reports/",
        report_views.toggleUserReports,
        name="toggleUserReports",
    ),

    path("report/", report_views.submitUserReport, name="submitUserReport"),

    path("idea/", idea_views.captureUserIdea, name="captureUserIdea"),
    path("idea/edit/", idea_views.saveUserIdea, name="saveUserIdea"),

    path("player/<int:player_id>/", views.viewPlayer, name="viewPlayer"),

    path("card/<int:card_id>/", views.viewCard, name="viewCard"),

    path("game/reset/", views.resetGames, name="resetGames"),

    path("game/<int:game_id>/", views.viewGame, name="viewGame"),
    path("game/initialize/", views.initializeGame, name="initializeGame"), #endpoint for submit button
    path("game/create/<int:player_id>/", views.createGame, name="createGame"),
    path("game/<int:game_id>/<int:player_id>/", views.viewGameAsPlayer, name="viewGameAsPlayer"),
    path("game/<int:game_id>/<int:player_id>/confirm", views.confirmChallenge, name="confirmChallenge"),
    path("game/<int:game_id>/board/<int:player_id>/", views.viewBoard, name="viewBoard"),
    path("game/<int:game_id>/board/<int:player_id>/action/", views.boardAction, name="boardAction"),
    path("game/<int:game_id>/result/<int:player_id>/", views.viewResult, name="viewResult"),

    path("api/schema/", api_views.openapi_schema, name="apiSchema"),
    path("api/docs/", api_views.swagger_ui, name="apiSwaggerUI"),
    path("api/games/reset/", api_views.api_reset_games, name="apiResetGames"),
    path("api/games/<int:game_id>/board/<int:player_id>/", api_views.api_board_state, name="apiBoardState"),
    path("api/games/<int:game_id>/board/<int:player_id>/play/", api_views.api_play_cards, name="apiPlayCardsAction"),
    path("api/games/<int:game_id>/board/<int:player_id>/draw/", api_views.api_draw_card, name="apiDrawCardAction"),
    path("api/games/<int:game_id>/board/<int:player_id>/end-turn/", api_views.api_end_turn, name="apiEndTurnAction"),
]
