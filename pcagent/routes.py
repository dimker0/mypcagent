# -*- coding: utf-8 -*-
"""Таблица команд интерфейса."""

from . import api_core, api_git, api_sched, api_tg, api_video, util


def _build_routes():
    return {"chat": api_core.api_chat, "stop": api_core.api_stop, "mcp_list": api_core.api_mcp_list, "mcp_add": api_core.api_mcp_add, "mcp_remove": api_core.api_mcp_remove,
              "mcp_restart": api_core.api_mcp_restart, "mcp_trust": api_core.api_mcp_trust,
              "mcp_market_search": api_core.api_mcp_market_search, "mcp_market_install": api_core.api_mcp_market_install,
              "sandbox_set": api_core.api_sandbox_set, "stream_stop": api_core.api_stream_stop,
              "skills_sync": api_core.api_skills_sync,
              "assets_list": api_core.api_assets_list,
              "gamedev_start": api_core.api_gamedev_start, "gamedev_reload": api_core.api_gamedev_reload,
              "gamedev_stop": api_core.api_gamedev_stop, "gamedev_status": api_core.api_gamedev_status,
              "gamedev_tools": api_core.api_gamedev_tools, "gamedev_playtest": api_core.api_gamedev_playtest,
              "gamedev_checks": api_core.api_gamedev_checks,
              "gamedev_save_scene": api_core.api_gamedev_save_scene,
              "gamedev_install": api_core.api_gamedev_install,
              "creative_3d": api_core.api_creative_3d,
              "editor_read": api_core.api_editor_read, "editor_save": api_core.api_editor_save,
              "rag_status": api_core.api_rag_status, "rag_reindex": api_core.api_rag_reindex, "rag_set": api_core.api_rag_set,
              "confirm": api_core.api_confirm, "diff_answer": api_core.api_diff_answer, "auto": api_core.api_auto, "confirm_mode": api_core.api_confirm_mode, "trusted_folder": api_core.api_trusted_folder,
              "setup": api_core.api_setup, "model": api_core.api_model, "reset": api_core.api_reset,
              "workspace": api_core.api_workspace, "local_scan": api_core.api_local_scan,
              "local_setup": api_core.api_local_setup, "models": api_core.api_models, "mode": api_core.api_mode, "undo": api_core.api_undo, "preview": api_core.api_preview,
              "compact": api_core.api_compact, "ctx_set": api_core.api_ctx_set, "autopilot": api_core.api_autopilot, "make_game": api_core.api_make_game, "probe": api_core.api_probe, "force_text": api_core.api_force_text, "verify": api_core.api_verify, "review_set": api_core.api_review_set, "docker_set": api_core.api_docker_set,
              "media_list": api_video.api_media_list, "make_video": api_video.api_make_video, "video_install": api_video.api_video_install,
              "sched_list": api_sched.api_sched_list, "sched_add": api_sched.api_sched_add, "sched_del": api_sched.api_sched_del,
              "sched_toggle": api_sched.api_sched_toggle, "sched_run": api_sched.api_sched_run, "tg_status": api_tg.api_tg_status, "tg_setup": api_tg.api_tg_setup, "tg_off": api_tg.api_tg_off,
              "tunnel_status": api_core.api_tunnel_status, "tunnel_set": api_core.api_tunnel_set,
              "history": api_git.api_history, "git_init": api_git.api_git_init, "git_auto": api_git.api_git_auto, "restore": api_git.api_restore,
              "publish_save": api_git.api_publish_save, "publish": api_git.api_publish, "plan": api_core.api_plan, "plan_mode": api_core.api_plan_mode, "prices": api_core.api_prices, "rules": api_core.api_rules, "pick": api_core.api_pick, "open": api_core.api_open}


ROUTES = util.Lazy(_build_routes)
