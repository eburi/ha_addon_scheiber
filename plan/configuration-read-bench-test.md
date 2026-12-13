# Bench test before releasing 7.8.0 (configuration read)

7.8.0 reads a Bloc 9's configuration over ISO-TP, as the display node
(`04 1C 00`). Every frame matches what the installer's tool sent in
`docs/protocol/captures/bloc9-config-read-write.txt`, but the add-on has never
done it on a bus. Not known: whether a read collides with the Scheiber display
while a person has a device page open there, since both use the requester
`00041C00` and the display answers flow control on `00061C00` too.

## Set-up

- `allow_configuration_read: true`, the add-on on the boat's bus, a
  `candump -L` of the whole bus running for the session.
- One configured Bloc 9 whose outputs are not safety-critical.

## Steps and what to watch

1. **Plain read, display idle.** Press "Read this module's configuration".
   Expect: in the capture, `0004<module>#1008220000000004`, the module's
   `30 02 14`, `#211C00`, then 171 answer frames on `00041C00` and 35 of our
   `00061C00#300514`; the UI shows the bindings and codes. Watch: no output
   changes state, the module's heartbeat bytes 2-4 do not change, no `2E` or
   `6E` frame appears.
2. **Repeat** three times: the images must be identical (as in five weeks of
   captures).
3. **Display page open.** Open that module's device page on the Scheiber
   display (its own read happens then) and, while it is open, press read.
   Expect the add-on to refuse ("another node is reading") or abort ("another
   transfer appeared"). Watch the display: does it show an error, hang, lose
   the page, or show wrong values? Does the module answer two readers
   interleaved?
4. **Read, then open the display page** during the five seconds of the
   read. Same things to watch, from the display's side.
5. **Other modules.** Read every Bloc 9 once. The keypad lamps and display
   tiles must not change.
6. After the session: power-cycle nothing; check every heartbeat signature
   is unchanged (the diagnostic sensors of 7.6.0).

Release only if steps 1, 2 and 5 are clean and steps 3-4 at worst refuse or
abort the add-on's read without affecting the display.

## A blind spot to know

If the display and the add-on ask the same Bloc 9 at the same instant, their
first frames are byte-identical on the same identifier and the module sees
one request; both then answer its flow control. The add-on catches the
display's `30 05 14` only when it is not sent at the same instant as its own.
Step 3 is where this would show: two `00061C00#300514` within a millisecond.
