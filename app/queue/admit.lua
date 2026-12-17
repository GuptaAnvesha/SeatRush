-- admit.lua: let the next N users out of the waiting room, in order.
--
-- KEYS[1]  queue:<E>   ZSET  user id -> sequence number
--
-- ARGV[1]  how many users to admit
-- ARGV[2]  how long an admission lasts, in seconds
-- ARGV[3]  key prefix for admission flags, "admitted:<E>:"
--
-- Returns the admitted user ids, first in line first.
--
-- Popping from the queue and setting the flags happen in one script, so a
-- worker crash cannot leave a user removed from the queue but not admitted.

local popped = redis.call('ZPOPMIN', KEYS[1], tonumber(ARGV[1]))
local users = {}

for i = 1, #popped, 2 do
  redis.call('SET', ARGV[3] .. popped[i], '1', 'EX', tonumber(ARGV[2]))
  users[#users + 1] = popped[i]
end

return users
