import hashlib
import hmac
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, Form, HTTPException, Header, Request, status
from jose import JWTError, jwt
from sqlalchemy import func
from sqlalchemy.orm import Session

import database
import models

ENV_ACTUAL = os.getenv("ENV", "production").strip().lower()
SECRET_KEY = os.getenv("SECRET_KEY", "").strip()

if not SECRET_KEY or len(SECRET_KEY) < 32:
    if ENV_ACTUAL != "development":
        raise RuntimeError(
            "CRÍTICO: Falta SECRET_KEY o es menor a 32 caracteres en entorno de producción."
        )
    SECRET_KEY = secrets.token_hex(32)

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 480


def obtener_password_hash(password: str) -> str:
    password_bytes = password.encode("utf-8")[:72]
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password_bytes, salt).decode("utf-8")


def verificar_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    try:
        password_bytes = plain_password.encode("utf-8")[:72]
        hashed_bytes = hashed_password.encode("utf-8")
        return bcrypt.checkpw(password_bytes, hashed_bytes)
    except Exception:
        return False


def _firma_sesion(usuario: models.Usuario) -> str:
    rol_val = usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)
    raw = f"{(usuario.contrasena_hash or '')[-12:]}:{rol_val}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def crear_token_acceso(data: dict, usuario: models.Usuario | None = None) -> str:
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "iat": now})
    if usuario is not None:
        to_encode["sig"] = _firma_sesion(usuario)
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def generar_token_csrf(session_hint: str = "") -> str:
    nonce = secrets.token_hex(16)
    firma = hmac.new(
        SECRET_KEY.encode("utf-8"),
        f"{nonce}:{session_hint}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:24]
    return f"{nonce}.{firma}"


def validar_token_csrf(token: str | None, session_hint: str = "") -> bool:
    if not token or "." not in token:
        return False
    nonce, firma_recibida = token.split(".", 1)
    firma_esperada = hmac.new(
        SECRET_KEY.encode("utf-8"),
        f"{nonce}:{session_hint}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:24]
    return secrets.compare_digest(firma_recibida, firma_esperada)


def es_entorno_seguro(request: Request) -> bool:
    if os.getenv("RENDER") or os.getenv("HTTPS") == "1" or ENV_ACTUAL == "production":
        return True
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return proto == "https"


def obtener_usuario_actual(request: Request, db: Session = Depends(database.get_db)):
    token = request.cookies.get("access_token")
    if not token:
        return None
    try:
        if token.startswith("Bearer "):
            token = token.split(" ", 1)[1].strip()
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str | None = payload.get("sub")
        sig_token: str | None = payload.get("sig")
        if not username or not sig_token:
            return None
    except JWTError:
        return None

    user = (
        db.query(models.Usuario)
        .filter(func.lower(models.Usuario.usuario) == username.strip().lower())
        .first()
    )
    if not user:
        return None
    if not secrets.compare_digest(sig_token, _firma_sesion(user)):
        return None
    return user


class PermisoRol:
    def __init__(self, roles_permitidos: list[str]):
        self.roles_permitidos = roles_permitidos

    def __call__(self, usuario: models.Usuario = Depends(obtener_usuario_actual)):
        if not usuario:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="No autenticado. Por favor inicie sesión.",
            )
        rol_val = usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)
        if rol_val not in self.roles_permitidos:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Acceso denegado. Permisos insuficientes para esta operación comercial.",
            )
        return usuario


def exigir_csrf(
    csrf_token: str = Form(""),
    usuario: models.Usuario | None = Depends(obtener_usuario_actual),
):
    if not validar_token_csrf(csrf_token, str(usuario.id) if usuario else "anon"):
        raise HTTPException(status_code=403, detail="Token de seguridad inválido. Recarga la página.")


_PETICIONES: dict[str, list[float]] = {}
_CANDADO = threading.Lock()


def limitar(nombre: str, maximo: int, ventana_seg: int = 60):
    """Límite en memoria por usuario (o IP). Válido para una sola instancia."""
    def dependencia(request: Request, usuario: models.Usuario | None = Depends(obtener_usuario_actual)):
        quien = usuario.id if usuario else (request.client.host if request.client else "anon")
        clave, ahora = f"{nombre}:{quien}", time.monotonic()
        with _CANDADO:
            if len(_PETICIONES) > 5000:
                _PETICIONES.clear()
            recientes = [t for t in _PETICIONES.get(clave, []) if ahora - t < ventana_seg]
            if len(recientes) >= maximo:
                raise HTTPException(status_code=429, detail="Demasiadas solicitudes. Espera un momento.")
            recientes.append(ahora)
            _PETICIONES[clave] = recientes
    return Depends(dependencia)


def exigir_csrf_json(
    x_csrf_token: str | None = Header(None),
    usuario=Depends(obtener_usuario_actual),
):
    """CSRF para peticiones JSON: el token viaja en el encabezado X-CSRF-Token."""
    if not validar_token_csrf(x_csrf_token, str(usuario.id) if usuario else "anon"):
        raise HTTPException(status_code=403, detail="Sesión vencida: recarga la página")
