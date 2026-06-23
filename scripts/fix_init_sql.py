"""
修改 init.sql，把所有 camelCase 列名用双引号包裹。
这样 Postgres 会保留大小写，与 SQLAlchemy 模型一致。
"""

import re

with open('docker/postgres/init.sql', 'r', encoding='utf-8') as f:
    content = f.read()

skipWords = {
    'uuid_generate_v4', 'ivfflat', 'vector_cosine_ops',
    'pg_trgm', 'uuid', 'vector', 'jsonb', 'text', 'timestamp',
}


def quoteCamelCase(match):
    word = match.group(0)
    if word in skipWords or word.lower() in skipWords:
        return word
    if any(c.isupper() for c in word[1:]) and word[0].islower():
        return f'"{word}"'
    return word


lines = content.split('\n')
newLines = []
for line in lines:
    stripped = line.strip()
    if stripped.startswith('--') or not stripped:
        newLines.append(line)
        continue
    newLine = re.sub(r'\b[a-z]+[A-Z][a-zA-Z]*\b', quoteCamelCase, line)
    newLines.append(newLine)

result = '\n'.join(newLines)
with open('docker/postgres/init.sql', 'w', encoding='utf-8') as f:
    f.write(result)

print('Done: quoted camelCase column names')
