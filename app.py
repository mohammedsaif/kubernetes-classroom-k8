import os
import socket
import asyncio
from contextlib import asynccontextmanager

import httpx
import psycopg
import redis
from pymongo import MongoClient
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

ROLE = os.getenv('ROLE', 'gateway')
POD = socket.gethostname()
USERS = 'http://users-api.users.svc.cluster.local:8000'
ORDERS = 'http://orders-api.orders.svc.cluster.local:8000'
USERS_DB = 'postgresql://demo:demo123@postgres.users-db.svc.cluster.local:5432/demo'
ORDERS_DB = 'postgresql://demo:demo123@postgres.orders-db.svc.cluster.local:5432/demo'
REDIS = 'redis://redis.cache.svc.cluster.local:6379/0'
MONGO = 'mongodb://mongo.documents.svc.cluster.local:27017/'

@asynccontextmanager
async def lifespan(app):
    if ROLE in ('users', 'orders'):
        db = USERS_DB if ROLE == 'users' else ORDERS_DB
        for attempt in range(40):
            try:
                with psycopg.connect(db, connect_timeout=2) as conn:
                    conn.execute('CREATE TABLE IF NOT EXISTS items (id SERIAL PRIMARY KEY, name TEXT NOT NULL)')
                    conn.commit()
                break
            except psycopg.OperationalError:
                if attempt == 39:
                    raise
                await asyncio.sleep(2)
    yield

app = FastAPI(title=f'Classroom {ROLE} API', lifespan=lifespan)

class Item(BaseModel):
    name: str

@app.get('/health')
def health():
    return {'status': 'ok', 'role': ROLE, 'pod': POD}

@app.get('/whoami')
def whoami():
    return {'role': ROLE, 'pod': POD}

@app.get('/items')
def list_items():
    if ROLE not in ('users', 'orders'):
        raise HTTPException(404)
    db = USERS_DB if ROLE == 'users' else ORDERS_DB
    with psycopg.connect(db) as conn:
        rows = conn.execute('SELECT id, name FROM items ORDER BY id DESC LIMIT 30').fetchall()
    return {'role': ROLE, 'pod': POD, 'items': [{'id': i, 'name': n} for i, n in rows]}

@app.post('/items')
def add_item(item: Item):
    if ROLE not in ('users', 'orders'):
        raise HTTPException(404)
    db = USERS_DB if ROLE == 'users' else ORDERS_DB
    with psycopg.connect(db) as conn:
        row = conn.execute('INSERT INTO items(name) VALUES (%s) RETURNING id', (item.name,)).fetchone()
        conn.commit()
    return {'id': row[0], 'name': item.name, 'pod': POD}

@app.get('/documents')
def documents():
    if ROLE != 'orders':
        raise HTTPException(404)
    with MongoClient(MONGO, serverSelectionTimeoutMS=3000) as client:
        titles = list(client.demo.documents.find({}, {'_id': 0, 'title': 1}).limit(30))
    return {'documents': titles}

@app.post('/documents')
def add_document(item: Item):
    if ROLE != 'orders':
        raise HTTPException(404)
    with MongoClient(MONGO, serverSelectionTimeoutMS=3000) as client:
        client.demo.documents.insert_one({'title': item.name})
    return {'saved': item.name}

@app.get('/call/{service}')
async def call(service: str):
    if ROLE != 'gateway' or service not in ('users', 'orders'):
        raise HTTPException(404)
    url = USERS if service == 'users' else ORDERS
    async with httpx.AsyncClient(timeout=5) as client:
        response = await client.get(url + '/whoami')
        response.raise_for_status()
    return {'gateway_pod': POD, 'upstream': response.json()}

@app.get('/aggregate')
async def aggregate():
    if ROLE != 'gateway':
        raise HTTPException(404)
    cache = redis.Redis.from_url(REDIS, socket_connect_timeout=2)
    saved = cache.get('summary')
    if saved:
        return {'cache': 'HIT', 'gateway_pod': POD, 'data': __import__('json').loads(saved)}
    async with httpx.AsyncClient(timeout=5) as client:
        a, b = await asyncio.gather(client.get(USERS + '/items'), client.get(ORDERS + '/items'))
        a.raise_for_status()
        b.raise_for_status()
    data = {'users': a.json(), 'orders': b.json()}
    cache.setex('summary', 10, __import__('json').dumps(data))
    return {'cache': 'MISS', 'gateway_pod': POD, 'data': data}

@app.get('/cpu')
def cpu():
    if ROLE not in ('gateway', 'users', 'orders'):
        raise HTTPException(404)
    import time
    end = time.monotonic() + 0.25
    while time.monotonic() < end:
        pass
    return {'pod': POD, 'result': 'done'}

@app.get('/status')
async def status():
    if ROLE != 'monitoring':
        raise HTTPException(404)
    results = {}
    async with httpx.AsyncClient(timeout=3) as client:
        for name, url in [('users', USERS), ('orders', ORDERS)]:
            try:
                response = await client.get(url + '/health')
                results[name] = 'UP' if response.status_code == 200 else 'DOWN'
            except httpx.HTTPError:
                results[name] = 'DOWN'
    return {'services': results, 'monitor_pod': POD}
