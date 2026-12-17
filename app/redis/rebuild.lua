-- rebuild.lua: reset one event's Redis state from Postgres, atomically.
--
-- KEYS[1]  ev:<E>:available   SET
-- KEYS[2]  ev:<E>:holds       ZSET
-- KEYS[3]  ev:<E>:owners      HASH
-- KEYS[4]  ev:<E>:sold        SET
-- KEYS[5]  ev:<E>:ready       marker
--
-- ARGV[1]            n, the number of seats Postgres says are AVAILABLE
-- ARGV[2 .. n+1]     those seat ids
-- ARGV[n+2 .. end]   seat ids Postgres says are SOLD
--
-- Live holds are kept: a seat that Postgres calls AVAILABLE but that is in the
-- holds ZSET stays held. A seat Postgres calls SOLD loses any hold.
-- After a FLUSHALL there are no holds, so every unsold seat becomes available
-- and in-flight holders find out when they try to pay.

local n = tonumber(ARGV[1])

redis.call('DEL', KEYS[1], KEYS[4])

for i = 2, n + 1 do
  if redis.call('ZSCORE', KEYS[2], ARGV[i]) == false then
    redis.call('SADD', KEYS[1], ARGV[i])
  end
end

for i = n + 2, #ARGV do
  redis.call('SADD', KEYS[4], ARGV[i])
  redis.call('ZREM', KEYS[2], ARGV[i])
  redis.call('HDEL', KEYS[3], ARGV[i])
end

redis.call('SET', KEYS[5], '1')
return n
