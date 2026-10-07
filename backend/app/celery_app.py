import os
import platform
from celery import Celery
from celery.schedules import crontab

redis_url = os.getenv('REDIS_URL', 'redis://redis:6379/0')

celery_app = Celery(
    "celery_app", 
    broker = redis_url,
    backend = redis_url, 
    imports = ['app.tasks.update_popular_tracks', 'app.tasks.update_popular_entities']
    )

if platform.system() == 'windows':
    celery_app.conf.worker_pool = 'solo'
else: 
    celery_app.conf.worker_pool = 'prefork' 


celery_app.conf.update(
    task_serializer = "json", 
    accept_content = ["json"], 
    result_serializer = "json", 
    timezone = 'UTC',
    enable_utc = True, 
    task_track_started = True, 
    task_time_limit = 30 * 60, 

    task_default_queue="default", 
    task_routes={
        "app.tasks.update_popular_tracks.aggregate_*": {"queue": "aggregation"},
    },
    worker_prefetch_multiplier=1, 
    worker_max_tasks_per_child=1000,
)

celery_app.conf.beat_schedule = {
    'refresh_current_activity_charts': {
        'task': 'refresh_current_activity_charts_task',
        'schedule': crontab(minute=15),
        'options': {'queue': 'aggregation'},
    },
    'finalize_completed_activity_charts': {
        'task': 'finalize_completed_activity_charts_task',
        'schedule': crontab(hour=0, minute=10),
        'options': {'queue': 'aggregation'},
    },
    'refresh_current_charts': {
        'task': 'refresh_current_charts_task',
        'schedule': crontab(minute=10),
        'options': {'queue': 'aggregation'},
    },
    'finalize_completed_charts': {
        'task': 'finalize_completed_charts_task',
        'schedule': crontab(hour=0, minute=5),
        'options': {'queue': 'aggregation'}
    },
    'cleanup_old_play_events': {
        'task': 'clean_up_task',
        'schedule': crontab(hour=3, minute=0), 
        'options': {'queue': 'aggregation'}
    }

}
