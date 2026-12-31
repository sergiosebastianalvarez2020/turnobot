"""Capa de conversaciones y escalamiento humano (scoped por business_id).

Proporciona helpers para:
- Gestionar sesiones de conversación por cliente/negocio
- Almacenar mensajes (user/assistant/human)
- Detectar y gestionar escalamientos a humano
- Analytics de preguntas frecuentes y sin respuesta
"""

import hashlib
import json
import logging
import re
import secrets
import sqlite3
import uuid
from urllib.parse import quote

from database.database import get_backend, get_connection

logger = logging.getLogger(__name__)


def _normalize_question(text):
    """Normaliza una pregunta para agrupación: minúsculas, sin puntuación, espacios."""
    text = text.strip().lower()
    text = re.sub(r"[¿?¡!.,;:]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


def _question_hash(text):
    """Genera hash simple de pregunta normalizada."""
    normalized = _normalize_question(text)
    return hashlib.md5(normalized.encode()).hexdigest()[:16]


def get_or_create_conversation_session_scoped(
    business_id, customer_phone, customer_name=None, customer_email=None
):
    """Obtiene o crea una sesión de conversación para un cliente en un negocio.

    La sesión se identifica por (business_id, customer_phone).
    """
    connection = get_connection()
    try:
        phone = (customer_phone or "").strip()
        if not phone:
            return None

        row = connection.execute(
            """
            SELECT id, business_id, customer_phone, customer_name, customer_email,
                   status, needs_human, human_requested_at, resolved_at, created_at, updated_at
            FROM conversation_sessions
            WHERE business_id = ? AND customer_phone = ?
            """,
            (business_id, phone),
        ).fetchone()

        if row:
            # Actualizar nombre/email si se proporcionaron y son nuevos
            updates = []
            params = []
            if (
                customer_name
                and customer_name.strip()
                and row["customer_name"] != customer_name.strip()
            ):
                updates.append("customer_name = ?")
                params.append(customer_name.strip())
            if (
                customer_email
                and customer_email.strip()
                and row["customer_email"] != customer_email.strip()
            ):
                updates.append("customer_email = ?")
                params.append(customer_email.strip().lower())

            if updates:
                params.extend([business_id, phone])
                connection.execute(
                    f"UPDATE conversation_sessions SET {', '.join(updates)}, updated_at = CURRENT_TIMESTAMP WHERE business_id = ? AND customer_phone = ?",
                    params,
                )
                connection.commit()
            return _row_to_dict(row)

        # Crear nueva sesión
        try:
            cursor = connection.execute(
                """
                INSERT INTO conversation_sessions
                    (business_id, customer_phone, customer_name, customer_email, status, needs_human)
                VALUES (?, ?, ?, ?, 'active', 0)
                """,
                (business_id, phone, customer_name, customer_email),
            )
        except sqlite3.IntegrityError:
            # Carrera del UNIQUE (business_id, customer_phone): otra petición
            # creó la sesión entre el SELECT y el INSERT. Se relee la ganadora.
            connection.rollback()
            row = connection.execute(
                """
                SELECT id, business_id, customer_phone, customer_name, customer_email,
                       status, needs_human, human_requested_at, resolved_at, created_at, updated_at
                FROM conversation_sessions
                WHERE business_id = ? AND customer_phone = ?
                """,
                (business_id, phone),
            ).fetchone()
            if row is not None:
                return _row_to_dict(row)
            raise
        connection.commit()
        session_id = cursor.lastrowid
        return get_conversation_session_by_id_scoped(session_id, business_id)
    finally:
        connection.close()


def get_conversation_session_by_id_scoped(session_id, business_id):
    """Obtiene una sesión de conversación por ID, scoped por business_id."""
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT id, business_id, customer_phone, customer_name, customer_email,
                   status, needs_human, human_requested_at, resolved_at, created_at, updated_at,
                   public_token
            FROM conversation_sessions
            WHERE id = ? AND business_id = ?
            """,
            (session_id, business_id),
        ).fetchone()
        return _row_to_dict(row)
    finally:
        connection.close()


def get_public_conversation_session_scoped(public_token, business_id):
    """Devuelve estado mínimo de la sesión pública del negocio indicado."""
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT id, status, business_id FROM conversation_sessions WHERE public_token=? AND business_id=?",
            (public_token, business_id),
        ).fetchone()
        return _row_to_dict(row)
    finally:
        connection.close()


def list_conversation_sessions_scoped(business_id, status=None, limit=50, offset=0):
    """Lista sesiones de conversación de un negocio, con filtros opcionales."""
    connection = get_connection()
    try:
        query = """
            SELECT cs.id, cs.business_id, cs.customer_phone, cs.customer_name, cs.customer_email,
                   cs.status, cs.needs_human, cs.human_requested_at, cs.resolved_at,
                   cs.created_at, cs.updated_at,
                   (SELECT content FROM conversation_messages cm
                    WHERE cm.session_id = cs.id
                    ORDER BY cm.created_at DESC LIMIT 1) as last_message,
                   (SELECT COUNT(*) FROM conversation_messages cm
                    WHERE cm.session_id = cs.id AND cm.needs_human) as unread_human_count
            FROM conversation_sessions cs
            WHERE cs.business_id = ?
        """
        params = [business_id]
        if status:
            query += " AND cs.status = ?"
            params.append(status)
        query += " ORDER BY cs.updated_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = connection.execute(query, params).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        connection.close()


def count_conversation_sessions_scoped(business_id, status=None):
    """Cuenta sesiones de conversación de un negocio."""
    connection = get_connection()
    try:
        query = "SELECT COUNT(*) FROM conversation_sessions WHERE business_id = ?"
        params = [business_id]
        if status:
            query += " AND status = ?"
            params.append(status)
        return connection.execute(query, params).fetchone()[0]
    finally:
        connection.close()


def add_conversation_message_scoped(session_id, business_id, role, content, needs_human=0):
    """Añade un mensaje a una conversación."""
    connection = get_connection()
    try:
        # Verificar que la sesión pertenece al negocio
        session = connection.execute(
            "SELECT id FROM conversation_sessions WHERE id = ? AND business_id = ?",
            (session_id, business_id),
        ).fetchone()
        if not session:
            return None

        cursor = connection.execute(
            """
            INSERT INTO conversation_messages (session_id, role, content, needs_human)
            VALUES (?, ?, ?, ?)
            """,
            (session_id, role, content, needs_human),
        )
        # Actualizar timestamp de la sesión
        connection.execute(
            "UPDATE conversation_sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (session_id,),
        )
        connection.commit()
        return cursor.lastrowid
    finally:
        connection.close()


def get_conversation_messages_scoped(session_id, business_id):
    """Obtiene todos los mensajes de una sesión."""
    connection = get_connection()
    try:
        # Verificar que la sesión pertenece al negocio
        session = connection.execute(
            "SELECT id FROM conversation_sessions WHERE id = ? AND business_id = ?",
            (session_id, business_id),
        ).fetchone()
        if not session:
            return []

        rows = connection.execute(
            """
            SELECT id, session_id, role, content, needs_human, created_at
            FROM conversation_messages
            WHERE session_id = ?
            ORDER BY created_at
            """,
            (session_id,),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        connection.close()


def request_human_handoff_scoped(session_id, business_id):
    """Marca una sesión como requiriendo atención humana."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            UPDATE conversation_sessions
            SET status = 'needs_human', needs_human = TRUE,
                human_requested_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND business_id = ? AND status != 'human_resolved'
            """,
            (session_id, business_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def confirm_human_handoff_scoped(public_token, business_id, public_base_url):
    """Registra una confirmación pública y encola avisos al staff activo.

    La transición de estado y las filas de outbox comparten una transacción.
    Un handoff ya pendiente devuelve ``created=False`` y no vuelve a encolar.
    """
    from email_validation import is_valid_email

    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE" if get_backend() == "sqlite" else "BEGIN")
        session = connection.execute(
            """SELECT id, business_id, customer_name, status
               FROM conversation_sessions WHERE public_token = ? AND business_id = ?""",
            (public_token, business_id),
        ).fetchone()
        if session is None:
            connection.rollback()
            return {"created": False, "found": False, "queued": 0}
        created = session["status"] != "needs_human"
        if created:
            cursor = connection.execute(
                """UPDATE conversation_sessions
                   SET status='needs_human', needs_human=TRUE,
                       human_requested_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP
                   WHERE id=? AND business_id=? AND status != 'needs_human'""",
                (session["id"], business_id),
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return {"created": False, "found": True, "queued": 0}

        settings = connection.execute(
            "SELECT business_name, notifications_enabled FROM business_settings WHERE business_id = ?",
            (business_id,),
        ).fetchone()
        business = connection.execute(
            "SELECT name, slug FROM businesses WHERE id = ? AND active = TRUE", (business_id,)
        ).fetchone()
        latest_query = connection.execute(
            """SELECT content FROM conversation_messages
               WHERE session_id=? AND role='user' ORDER BY id DESC LIMIT 1""",
            (session["id"],),
        ).fetchone()
        query_text = (latest_query["content"] if latest_query else "") or ""
        query_text = query_text.strip()[:1200]

        queued = 0
        if settings and settings["notifications_enabled"] and business:
            recipients = connection.execute(
                """SELECT DISTINCT u.email FROM users u
                   JOIN business_users bu ON bu.user_id=u.id
                   JOIN roles r ON r.id=bu.role_id
                   WHERE bu.business_id=? AND u.active=TRUE
                     AND r.name IN ('owner', 'admin')""",
                (business_id,),
            ).fetchall()
            valid_recipients = sorted(
                {
                    row["email"].strip().lower()
                    for row in recipients
                    if row["email"] and is_valid_email(row["email"].strip())
                }
            )
            if not valid_recipients:
                logger.error(
                    "No hay responsable activo con email válido para business_id=%s", business_id
                )
            else:
                try:
                    from services.whatsapp.crypto import encrypt_secret

                    requested_at = connection.execute(
                        "SELECT human_requested_at FROM conversation_sessions WHERE id=? AND business_id=?",
                        (session["id"], business_id),
                    ).fetchone()["human_requested_at"]
                    detail_path = f"/b/{quote(business['slug'], safe='')}/admin/conversaciones/{session['id']}"
                    payload = json.dumps(
                        {
                            "business_name": settings["business_name"] or business["name"],
                            "customer_name": session["customer_name"] or "",
                            "query": query_text,
                            "reason": "El cliente confirmó que necesita atención humana.",
                            "requested_at": str(requested_at),
                            "detail_url": public_base_url.rstrip("/") + detail_path,
                        },
                        ensure_ascii=False,
                    )
                    encrypted = encrypt_secret(payload)
                    for destination in valid_recipients:
                        recipient_key = hashlib.sha256(destination.encode("utf-8")).hexdigest()[:16]
                        key = f"human-handoff:{session['id']}:{requested_at}:{recipient_key}"[:128]
                        inserted = connection.execute(
                            """INSERT INTO notification_queue
                               (business_id, channel, notification_type, destination, subject,
                                payload_encrypted, idempotency_key, status, scheduled_at,
                                created_at, updated_at)
                               VALUES (?, 'email', 'human_handoff', ?, ?, ?, ?, 'queued',
                                       CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                               ON CONFLICT (business_id, idempotency_key) DO NOTHING""",
                            (
                                business_id,
                                destination,
                                f"Solicitud de atención humana - {settings['business_name'] or business['name']}",
                                encrypted,
                                key,
                            ),
                        )
                        queued += max(0, inserted.rowcount)
                except Exception:
                    logger.exception(
                        "No se pudo encolar aviso de atención humana business_id=%s session_id=%s",
                        business_id,
                        session["id"],
                    )

        connection.commit()
        return {"created": created, "found": True, "queued": queued}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def resolve_human_handoff_scoped(session_id, business_id):
    """Marca una sesión como resuelta por humano."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            UPDATE conversation_sessions
            SET status = 'human_resolved', needs_human = FALSE,
                resolved_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND business_id = ?
            """,
            (session_id, business_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def get_needs_human_sessions_scoped(business_id):
    """Obtiene sesiones que requieren atención humana."""
    return list_conversation_sessions_scoped(business_id, status="needs_human")


def update_session_status_scoped(session_id, business_id, status):
    """Actualiza el estado de una sesión."""
    connection = get_connection()
    try:
        cursor = connection.execute(
            """
            UPDATE conversation_sessions
            SET status = ?, needs_human = CASE WHEN ? = 'needs_human' THEN TRUE ELSE FALSE END,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND business_id = ?
            """,
            (status, status, session_id, business_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


# ============================================================
# ANALYTICS: PREGUNTAS FRECUENTES Y SIN RESPUESTA
# ============================================================


def track_question_scoped(business_id, question_text, needs_human=0):
    """Registra una pregunta para analytics (agrupación simple por hash)."""
    if not question_text or not question_text.strip():
        return
    connection = get_connection()
    try:
        q_hash = _question_hash(question_text)
        q_text = question_text.strip()[:500]
        connection.execute(
            """
            INSERT INTO conversation_analytics (business_id, question_hash, question_text, count, needs_human_count, last_seen_at)
            VALUES (?, ?, ?, 1, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(business_id, question_hash) DO UPDATE SET
                count = conversation_analytics.count + 1,
                needs_human_count = conversation_analytics.needs_human_count + ?,
                last_seen_at = CURRENT_TIMESTAMP,
                question_text = ?
            """,
            (business_id, q_hash, q_text, 1 if needs_human else 0, 1 if needs_human else 0, q_text),
        )
        connection.commit()
    finally:
        connection.close()


def get_frequent_questions_scoped(business_id, limit=20):
    """Obtiene las preguntas más frecuentes de un negocio."""
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT question_text, count, needs_human_count, last_seen_at
            FROM conversation_analytics
            WHERE business_id = ?
            ORDER BY count DESC
            LIMIT ?
            """,
            (business_id, limit),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        connection.close()


def get_unanswered_questions_scoped(business_id, limit=20):
    """Obtiene preguntas que la IA no pudo responder (needs_human > 0)."""
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT question_text, count, needs_human_count, last_seen_at
            FROM conversation_analytics
            WHERE business_id = ? AND needs_human_count > 0
            ORDER BY needs_human_count DESC, last_seen_at DESC
            LIMIT ?
            """,
            (business_id, limit),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        connection.close()


def get_conversation_stats_scoped(business_id):
    """Obtiene estadísticas básicas de conversaciones para un negocio."""
    connection = get_connection()
    try:
        total_sessions = connection.execute(
            "SELECT COUNT(*) FROM conversation_sessions WHERE business_id = ?", (business_id,)
        ).fetchone()[0]
        total_messages = connection.execute(
            "SELECT COUNT(*) FROM conversation_messages cm JOIN conversation_sessions cs ON cm.session_id = cs.id WHERE cs.business_id = ?",
            (business_id,),
        ).fetchone()[0]
        needs_human = connection.execute(
            "SELECT COUNT(*) FROM conversation_sessions WHERE business_id = ? AND needs_human",
            (business_id,),
        ).fetchone()[0]
        resolved = connection.execute(
            "SELECT COUNT(*) FROM conversation_sessions WHERE business_id = ? AND status = 'human_resolved'",
            (business_id,),
        ).fetchone()[0]
        answered_by_ai = total_sessions - needs_human
        resolution_rate = round(
            (answered_by_ai / total_sessions * 100) if total_sessions > 0 else 0, 1
        )
        return {
            "total_sessions": total_sessions,
            "total_messages": total_messages,
            "needs_human": needs_human,
            "resolved": resolved,
            "answered_by_ai": answered_by_ai,
            "resolution_rate": resolution_rate,
        }
    finally:
        connection.close()


def get_opportunities_scoped(business_id, limit=20):
    """
    Detecta oportunidades de mejora: preguntas frecuentes en analytics
    que NO tienen entrada en business_knowledge.
    """
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT ca.question_text, ca.count, ca.needs_human_count, ca.last_seen_at
            FROM conversation_analytics ca
            LEFT JOIN business_knowledge bk
                ON bk.business_id = ca.business_id
                AND bk.active = 1
                AND (bk.question LIKE '%' || ca.question_text || '%'
                     OR ca.question_text LIKE '%' || bk.question || '%')
            WHERE ca.business_id = ?
                AND bk.id IS NULL
            ORDER BY ca.count DESC, ca.needs_human_count DESC, ca.last_seen_at DESC
            LIMIT ?
            """,
            (business_id, limit),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        connection.close()


def get_or_create_public_conversation_session_scoped(business_id, visitor_token=None):
    """Crea o recupera una sesión pública anónima para un negocio.

    Reutiliza una sesión solo cuando el visitante presenta su token opaco,
    ligado al negocio. Sin token válido crea una sesión independiente.
    """
    connection = get_connection()
    try:
        if isinstance(visitor_token, str) and 1 <= len(visitor_token) <= 200:
            row = connection.execute(
                """
                SELECT id, business_id, customer_phone, customer_name, customer_email,
                       status, needs_human, human_requested_at, resolved_at, created_at, updated_at,
                       public_token
                FROM conversation_sessions
                WHERE business_id = ? AND public_token = ?
                """,
                (business_id, visitor_token),
            ).fetchone()
            if row:
                return dict(row)

        anon_phone = f"anon_{uuid.uuid4().hex}"
        public_token = secrets.token_urlsafe(32)
        cursor = connection.execute(
            """
            INSERT INTO conversation_sessions
                (business_id, customer_phone, customer_name, customer_email, status, needs_human, public_token)
            VALUES (?, ?, ?, ?, 'active', 0, ?)
            """,
            (business_id, anon_phone, None, None, public_token),
        )
        connection.commit()
        session_id = cursor.lastrowid
        return get_conversation_session_by_id_scoped(session_id, business_id)
    finally:
        connection.close()


def get_conversation_messages_by_public_token_scoped(public_token, business_id):
    """Obtiene los mensajes de una sesión por public_token, validando el negocio.

    Devuelve None si la sesión no existe o no pertenece al negocio.
    """
    connection = get_connection()
    try:
        session = connection.execute(
            """
            SELECT id FROM conversation_sessions
            WHERE public_token = ? AND business_id = ?
            """,
            (public_token, business_id),
        ).fetchone()
        if not session:
            return None

        rows = connection.execute(
            """
            SELECT id, session_id, role, content, needs_human, created_at
            FROM conversation_messages
            WHERE session_id = ?
            ORDER BY created_at
            """,
            (session["id"],),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        connection.close()


def _row_to_dict(row):
    if row is None:
        return None
    return dict(row)
