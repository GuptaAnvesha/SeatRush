-- join.lua: put a user at the back of an event's waiting room.
--
-- KEYS[1]  queue:<E>        ZSET  user id -> sequence number
-- KEYS[2]  queue:<E>:seq    counter
-- KEYS[3]  queues           SET   of event ids that have a queue
--
-- ARGV[1]  user id
-- ARGV[2]  event id
--
-- Returns the user's zero-based position.
--
-- The score is a counter that only Redis increments, not a timestamp from an
-- API replica. Three replicas with slightly different clocks therefore cannot
-- reorder users: the order is the order in which Redis ran this script.
-- Joining twice keeps the original place.

if redis.call('ZSCORE', KEYS[1], ARGV[1]) == false then
  local seq = redis.call('INCR', KEYS[2])
  redis.call('ZADD', KEYS[1], seq, ARGV[1])
  redis.call('SADD', KEYS[3], ARGV[2])
end

return redis.call('ZRANK', KEYS[1], ARGV[1])
