# 🔊 Media Player Groups

This feature automatically creates [media player groups](https://www.home-assistant.io/integrations/media_player.group/) for an area with all the `media_player` entities for that area.

!!! warning
    This feature will not create a group if there are no `media_player` entities in the area.

## Turning off when the area is clear

With Media player control switched on, the group is turned off when the Area becomes clear.

!!! note "Nothing is switched while Home Assistant starts"
    Until Home Assistant has started, the players are not turned off; a clear that happens during the start is not carried out afterwards. The next change of the Area decides.

!!! note "A lost sensor is not an empty room"
    The players are only turned off when the absence was measured. If every presence sensor of the Area is `unavailable` or `unknown`, the clear timeout alone does not stop the playback; it goes on for as long as the sensors stay lost, without a time limit. When a sensor reports absence again and the Area was not occupied in between, the held-back switch-off is carried out once. Nothing is remembered over a reload. An Area without any presence sensor (only Presence Hold, or none) behaves as before.
