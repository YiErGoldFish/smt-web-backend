from jose import jwt
from app.core.auth import get_private_key, get_public_key, create_access_token
from datetime import datetime, timedelta

token = create_access_token({"sub": "A001"}, expires_delta=timedelta(seconds=-1))
payload = jwt.decode(token, get_public_key(), algorithms=["RS256"])
exp = payload.get("exp")
print("exp timestamp:", exp)
print("exp datetime:", datetime.fromtimestamp(exp))
print("now:", datetime.now(tz=None))
print("is expired:", datetime.fromtimestamp(exp) < datetime.now(tz=None))
