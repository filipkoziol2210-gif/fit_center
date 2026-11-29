import json
from functools import wraps

from django.db import connection, transaction
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods, require_GET

from .views import _error, _number, _read_json, _session_user_id, _server_error


def require_admin(view_func):
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        user_id = _session_user_id(request)
        if user_id is None:
            return _error("Brak autoryzacji.", status=401)
        try:
            # Schema administracyjna musi zostać przygotowana przed sprawdzeniem
            # is_active, bo starsze bazy mogą jeszcze nie mieć tej kolumny.
            _ensure_admin_schema()
            with connection.cursor() as cursor:
                cursor.execute("SELECT role, COALESCE(is_active, TRUE) FROM users WHERE id = %s LIMIT 1", [user_id])
                row = cursor.fetchone()
        except Exception:
            return _server_error("Nie udało się sprawdzić uprawnień administratora.")
        if not row or row[0] != "admin" or not row[1]:
            return _error("Brak uprawnień administratora.", status=403)
        return view_func(request, *args, **kwargs)
    return wrapped


def _ensure_admin_schema():
    with connection.cursor() as cursor:
        cursor.execute("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS admin_activity_logs (
                id BIGSERIAL PRIMARY KEY,
                actor_user_id INTEGER NULL,
                action VARCHAR(80) NOT NULL,
                entity VARCHAR(80) NOT NULL,
                entity_id BIGINT NULL,
                details TEXT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)


def _log(actor_id, action, entity, entity_id=None, details=""):
    try:
        _ensure_admin_schema()
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO admin_activity_logs
                    (actor_user_id, action, entity, entity_id, details)
                VALUES (%s, %s, %s, %s, %s)
                """,
                [actor_id, action, entity, entity_id, details[:1000]],
            )
    except Exception:
        pass


@require_GET
@require_admin
def api_admin_dashboard(request):
    try:
        _ensure_admin_schema()
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM users")
            users = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM users WHERE COALESCE(is_active, TRUE)")
            active_users = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'")
            admins = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM workouts")
            workouts = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM workout_sets")
            sets = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM body_measurements")
            measurements = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM meals")
            meals = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM foods")
            foods = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM exercises")
            exercises = cursor.fetchone()[0]
            cursor.execute("SELECT COALESCE(SUM(ws.weight * ws.reps), 0) FROM workout_sets ws")
            volume = float(cursor.fetchone()[0] or 0)
            cursor.execute("""
                SELECT DATE(created_at) AS day, COUNT(*)
                FROM users
                GROUP BY DATE(created_at)
                ORDER BY day DESC
                LIMIT 14
            """)
            registrations = [{"date": row[0].isoformat(), "count": row[1]} for row in cursor.fetchall()]
            cursor.execute("""
                SELECT e.name, COUNT(ws.id) AS uses
                FROM workout_sets ws
                INNER JOIN exercises e ON e.id = ws.exercise_id
                GROUP BY e.id, e.name
                ORDER BY uses DESC
                LIMIT 8
            """)
            popular_exercises = [{"name": row[0], "uses": row[1]} for row in cursor.fetchall()]
            cursor.execute("""
                SELECT action, entity, details, created_at
                FROM admin_activity_logs
                ORDER BY created_at DESC
                LIMIT 12
            """)
            logs = [
                {"action": row[0], "entity": row[1], "details": row[2] or "", "created_at": row[3].isoformat()}
                for row in cursor.fetchall()
            ]
        return JsonResponse({
            "stats": {
                "users": users, "active_users": active_users, "admins": admins,
                "workouts": workouts, "sets": sets, "measurements": measurements,
                "meals": meals, "foods": foods, "exercises": exercises, "volume": volume
            },
            "registrations": registrations,
            "popular_exercises": popular_exercises,
            "logs": logs,
        })
    except Exception:
        return _server_error("Nie udało się pobrać danych panelu administratora.")


@require_http_methods(["GET", "PUT", "DELETE"])
@require_admin
def api_admin_users(request):
    try:
        _ensure_admin_schema()
        if request.method == "GET":
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT
                        u.id, u.email, u.role, u.created_at,
                        COALESCE(u.is_active, TRUE),
                        COALESCE(w.workout_count, 0),
                        COALESCE(m.measurement_count, 0),
                        COALESCE(me.meal_count, 0)
                    FROM users u
                    LEFT JOIN (
                        SELECT user_id, COUNT(*) AS workout_count FROM workouts GROUP BY user_id
                    ) w ON w.user_id = u.id
                    LEFT JOIN (
                        SELECT user_id, COUNT(*) AS measurement_count FROM body_measurements GROUP BY user_id
                    ) m ON m.user_id = u.id
                    LEFT JOIN (
                        SELECT user_id, COUNT(*) AS meal_count FROM meals GROUP BY user_id
                    ) me ON me.user_id = u.id
                    ORDER BY u.id DESC
                """)
                users = [
                    {
                        "id": row[0], "email": row[1], "role": row[2],
                        "created_at": row[3].isoformat() if row[3] else None,
                        "is_active": bool(row[4]), "workouts": row[5],
                        "measurements": row[6], "meals": row[7],
                    }
                    for row in cursor.fetchall()
                ]
            return JsonResponse({"users": users})

        actor = _session_user_id(request)
        data = _read_json(request)
        user_id = data.get("id")
        if not user_id:
            return _error("Brak identyfikatora użytkownika.")

        with connection.cursor() as cursor:
            cursor.execute("SELECT email, role FROM users WHERE id = %s", [user_id])
            target = cursor.fetchone()
        if not target:
            return _error("Nie znaleziono użytkownika.", status=404)

        if request.method == "DELETE":
            if int(user_id) == actor:
                return _error("Nie możesz usunąć własnego konta administratora.")
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("DELETE FROM workout_sets WHERE workout_id IN (SELECT id FROM workouts WHERE user_id = %s)", [user_id])
                    cursor.execute("DELETE FROM workouts WHERE user_id = %s", [user_id])
                    cursor.execute("DELETE FROM body_measurements WHERE user_id = %s", [user_id])
                    cursor.execute("DELETE FROM meals WHERE user_id = %s", [user_id])
                    cursor.execute("DELETE FROM user_profiles WHERE user_id = %s", [user_id])
                    cursor.execute("DELETE FROM users WHERE id = %s", [user_id])
            _log(actor, "DELETE", "user", user_id, target[0])
            return JsonResponse({"success": True})

        role = data.get("role")
        is_active = data.get("is_active")
        if role not in ("user", "admin"):
            return _error("Nieprawidłowa rola.")
        if int(user_id) == actor and role != "admin":
            return _error("Nie możesz odebrać sobie roli administratora.")
        if int(user_id) == actor and is_active is False:
            return _error("Nie możesz zablokować własnego konta.")
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE users SET role = %s, is_active = %s WHERE id = %s",
                [role, bool(is_active), user_id],
            )
        _log(actor, "UPDATE", "user", user_id, f"{target[0]} -> {role}, active={bool(is_active)}")
        return JsonResponse({"success": True})
    except ValueError as exc:
        return _error(str(exc))
    except Exception:
        return _server_error("Nie udało się zmienić użytkownika.")


@require_http_methods(["GET", "POST", "PUT", "DELETE"])
@require_admin
def api_admin_exercises(request):
    try:
        if request.method == "GET":
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, name, target_muscle, equipment_type
                    FROM exercises ORDER BY name
                """)
                return JsonResponse({
                    "exercises": [
                        {"id": r[0], "name": r[1], "target_muscle": r[2] or "", "equipment_type": r[3] or ""}
                        for r in cursor.fetchall()
                    ]
                })

        actor = _session_user_id(request)
        data = _read_json(request)
        if request.method == "POST":
            name = str(data.get("name", "")).strip()
            if not name:
                return _error("Podaj nazwę ćwiczenia.")
            with connection.cursor() as cursor:
                cursor.execute("""
                    INSERT INTO exercises (name, target_muscle, equipment_type)
                    VALUES (%s, %s, %s) RETURNING id
                """, [name, str(data.get("target_muscle") or "").strip(), str(data.get("equipment_type") or "").strip()])
                item_id = cursor.fetchone()[0]
            _log(actor, "CREATE", "exercise", item_id, name)
            return JsonResponse({"success": True, "id": item_id}, status=201)

        item_id = data.get("id")
        if not item_id:
            return _error("Brak identyfikatora ćwiczenia.")
        if request.method == "DELETE":
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM workout_sets WHERE exercise_id = %s", [item_id])
                if cursor.fetchone()[0]:
                    return _error("Nie można usunąć ćwiczenia używanego w zapisanych treningach.", status=409)
                cursor.execute("DELETE FROM exercises WHERE id = %s", [item_id])
            _log(actor, "DELETE", "exercise", item_id)
            return JsonResponse({"success": True})

        name = str(data.get("name", "")).strip()
        if not name:
            return _error("Podaj nazwę ćwiczenia.")
        with connection.cursor() as cursor:
            cursor.execute("""
                UPDATE exercises
                SET name = %s, target_muscle = %s, equipment_type = %s
                WHERE id = %s
            """, [name, str(data.get("target_muscle") or "").strip(), str(data.get("equipment_type") or "").strip(), item_id])
        _log(actor, "UPDATE", "exercise", item_id, name)
        return JsonResponse({"success": True})
    except Exception:
        return _server_error("Nie udało się zmienić ćwiczenia.")


@require_http_methods(["GET", "POST", "PUT", "DELETE"])
@require_admin
def api_admin_foods(request):
    try:
        if request.method == "GET":
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, name, brand, calories_100g, protein_100g, carbs_100g, fats_100g
                    FROM foods ORDER BY name
                """)
                return JsonResponse({
                    "foods": [
                        {
                            "id": r[0], "name": r[1], "brand": r[2] or "",
                            "calories": float(r[3] or 0), "protein": float(r[4] or 0),
                            "carbs": float(r[5] or 0), "fats": float(r[6] or 0)
                        }
                        for r in cursor.fetchall()
                    ]
                })

        actor = _session_user_id(request)
        data = _read_json(request)
        if request.method == "POST":
            name = str(data.get("name", "")).strip()
            if not name:
                return _error("Podaj nazwę produktu.")
            values = [
                name, str(data.get("brand") or "").strip(),
                _number(data.get("calories"), "calories", minimum=0),
                _number(data.get("protein"), "protein", minimum=0),
                _number(data.get("carbs"), "carbs", minimum=0),
                _number(data.get("fats"), "fats", minimum=0),
            ]
            with connection.cursor() as cursor:
                cursor.execute("""
                    INSERT INTO foods
                        (name, brand, calories_100g, protein_100g, carbs_100g, fats_100g)
                    VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
                """, values)
                item_id = cursor.fetchone()[0]
            _log(actor, "CREATE", "food", item_id, name)
            return JsonResponse({"success": True, "id": item_id}, status=201)

        item_id = data.get("id")
        if not item_id:
            return _error("Brak identyfikatora produktu.")
        if request.method == "DELETE":
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM meal_entries WHERE food_id = %s", [item_id])
                if cursor.fetchone()[0]:
                    return _error("Nie można usunąć produktu używanego w posiłkach.", status=409)
                cursor.execute("DELETE FROM foods WHERE id = %s", [item_id])
            _log(actor, "DELETE", "food", item_id)
            return JsonResponse({"success": True})

        values = [
            str(data.get("name", "")).strip(), str(data.get("brand") or "").strip(),
            _number(data.get("calories"), "calories", minimum=0),
            _number(data.get("protein"), "protein", minimum=0),
            _number(data.get("carbs"), "carbs", minimum=0),
            _number(data.get("fats"), "fats", minimum=0),
            item_id,
        ]
        if not values[0]:
            return _error("Podaj nazwę produktu.")
        with connection.cursor() as cursor:
            cursor.execute("""
                UPDATE foods
                SET name = %s, brand = %s, calories_100g = %s,
                    protein_100g = %s, carbs_100g = %s, fats_100g = %s
                WHERE id = %s
            """, values)
        _log(actor, "UPDATE", "food", item_id, values[0])
        return JsonResponse({"success": True})
    except ValueError as exc:
        return _error(str(exc))
    except Exception:
        return _server_error("Nie udało się zmienić produktu.")


@require_GET
@require_admin
def api_admin_logs(request):
    try:
        _ensure_admin_schema()
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT l.id, l.action, l.entity, l.entity_id, l.details,
                       l.created_at, COALESCE(u.email, 'system')
                FROM admin_activity_logs l
                LEFT JOIN users u ON u.id = l.actor_user_id
                ORDER BY l.created_at DESC
                LIMIT 100
            """)
            logs = [
                {
                    "id": r[0], "action": r[1], "entity": r[2],
                    "entity_id": r[3], "details": r[4] or "",
                    "created_at": r[5].isoformat(), "actor": r[6],
                }
                for r in cursor.fetchall()
            ]
        return JsonResponse({"logs": logs})
    except Exception:
        return _server_error("Nie udało się pobrać logów.")


@require_GET
@require_admin
def api_admin_health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return JsonResponse({"database": "ok", "api": "ok"})
    except Exception:
        return JsonResponse({"database": "error", "api": "ok"}, status=503)
