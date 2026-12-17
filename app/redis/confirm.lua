-- confirm.lua: Postgres has sold a seat; make Redis agree.
--
-- KEYS[1]  ev:<E>:available   SET
-- KEYS[2]  ev:<E>:holds       ZSET
-- KEYS[3]  ev:<E>:owners      HASH
-- KEYS[4]  ev:<E>:sold        SET
--
-- ARGV[1]  seat id
-- ARGV[2]  owner token of the buyer
--
-- Returns 1 if the buyer still held the seat in Redis, 0 otherwise.
--
-- The cleanup happens in both cases. Postgres is the source of truth: if it
-- sold the seat to this buyer after their Redis hold had expired and someone
-- else picked the seat up, that newer hold is void. Its owner will fail the
-- conditional UPDATE in Postgres and be refunded.

local owner = redis.call('HGET', KEYS[3], ARGV[1])
local owned = 0
if owner == ARGV[2] then
  owned = 1
end

redis.call('ZREM', KEYS[2], ARGV[1])
redis.call('HDEL', KEYS[3], ARGV[1])
redis.call('SREM', KEYS[1], ARGV[1])
redis.call('SADD', KEYS[4], ARGV[1])

return owned
