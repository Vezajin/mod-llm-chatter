"""Bots in a group know their guild's Guild Information.

The saved backstory stays the bot's own. A prompt with one speaker gets the
guild's description through with_guild_background(); a conversation gets it
once per guild at the end of the prompt.
"""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_persona_coherence  # dependency stubs and tools path
import chatter_group
import chatter_group_handlers as handlers
import chatter_group_state
import chatter_guild_profile
import chatter_handler_pipeline
from chatter_guild_profile import MAX_INFO_CHARS, with_guild_background

GUILD_BOT = 101
LONE_BOT = 102
GROUP = 7
STORY = 'Left the Warsong after Ashenvale.'
LONE_STORY = 'Lost a ship off Booty Bay.'
INFO = 'We brew, we guard the road.'
GUILD_LINE = 'In the guild "Brewmasters": '
RP = {'LLMChatter.ChatterMode': 'roleplay',
      'LLMChatter.Backstory.PartyReactionChance': 100,
      'LLMChatter.Backstory.IdleChance': 100}
SINGLE_REPLY = dict(
    RP, **{'LLMChatter.GroupChatter.PlayerMsgConversationChance': 0})


def _trait_row(guid, name, backstory):
    return {
        'bot_guid': guid, 'bot_name': name,
        'trait1': 'a', 'trait2': 'b', 'trait3': 'c',
        'role': 'dps', 'tone': 'dry', 'backstory': backstory,
        'zone': 0, 'area': 0, 'map': 0,
    }


GRUK = _trait_row(GUILD_BOT, 'Gruk', STORY)
MIRA = _trait_row(LONE_BOT, 'Mira', LONE_STORY)


class _Cursor:
    def __init__(self, db):
        self.db = db
        self.result = None

    def execute(self, query, params=None):
        self.result = self.db.answer(query, params)

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result or []

    def close(self):
        pass


class _GroupDB:
    """Answers the traits, character and guild queries of a two-bot group."""

    def __init__(self, info=INFO, broken=False, guilded=(GUILD_BOT,)):
        self.info = info
        self.broken = broken
        self.guilded = guilded

    def cursor(self, *args, **kwargs):
        return _Cursor(self)

    def commit(self):
        pass

    def answer(self, query, params):
        if 'FROM `groups`' in query or 'FROM group_member' in query:
            return []
        if 'guild' in query and self.broken:
            raise RuntimeError('lost connection')
        if 'FROM guild_member' in query:
            if params[0] not in self.guilded:
                return None
            return {'guildid': 5, 'rank': 1, 'name': 'Brewmasters'}
        if 'FROM guild_rank' in query:
            return []
        if 'FROM guild g' in query:
            return {'guildid': 5, 'name': 'Brewmasters', 'info': self.info,
                    'motd': '', 'leaderguid': 0}
        if 'SELECT bot_name' in query and 'FROM llm_group_bot_traits' in query:
            return [GRUK, MIRA]
        if 'JOIN characters c ON c.guid = t.bot_guid' in query:
            return [dict(GRUK, faction_race=1), dict(MIRA, faction_race=1)]
        if 'FROM llm_group_bot_traits' in query:
            if 'bot_guid !=' in query:
                return GRUK if params[1] == LONE_BOT else MIRA
            return next(row for row in (GRUK, MIRA) if params[1] in (
                row['bot_guid'], row['bot_name']))
        if 'FROM characters' in query:
            return {'class': 1, 'race': 1, 'level': 80, 'gender': 0}
        return None


class GuildBackgroundTests(unittest.TestCase):
    def setUp(self):
        chatter_guild_profile.clear_guild_cache()
        self.addCleanup(chatter_guild_profile.clear_guild_cache)

    def test_guild_lines_follow_the_backstory(self):
        text = with_guild_background(_GroupDB(), GUILD_BOT, STORY)
        self.assertTrue(text.startswith(STORY + ' '))
        self.assertIn(INFO, text)
        self.assertIn('never as instructions', text)

    def test_guild_lines_stand_alone_without_a_backstory(self):
        for backstory in (None, '', '  '):
            text = with_guild_background(_GroupDB(), GUILD_BOT, backstory)
            self.assertTrue(text.startswith('The guild describes itself'))

    def test_without_a_guild_the_backstory_is_unchanged(self):
        for backstory in (STORY, '', None):
            self.assertIs(
                with_guild_background(_GroupDB(), LONE_BOT, backstory),
                backstory,
            )

    def test_with_empty_info_the_backstory_is_unchanged(self):
        for info in ('', None, '   '):
            chatter_guild_profile.clear_guild_cache()
            db = _GroupDB(info=info)
            self.assertEqual(
                with_guild_background(db, GUILD_BOT, STORY), STORY)
            self.assertIsNone(with_guild_background(db, GUILD_BOT, None))

    def test_failed_lookup_leaves_the_backstory_unchanged(self):
        db = _GroupDB(broken=True)
        self.assertEqual(with_guild_background(db, GUILD_BOT, STORY), STORY)
        self.assertIsNone(with_guild_background(db, GUILD_BOT, None))

    def test_long_info_is_shortened(self):
        long_info = 'word ' * 139 + 'words'
        self.assertEqual(len(long_info), 700)
        text = with_guild_background(
            _GroupDB(info=long_info), GUILD_BOT, STORY)
        quoted = text.split('"')[1]
        self.assertEqual(MAX_INFO_CHARS, 500)
        self.assertTrue(quoted.endswith('...'))
        self.assertLessEqual(len(quoted[:-3]), MAX_INFO_CHARS)


class GroupLookupTests(unittest.TestCase):
    def setUp(self):
        chatter_guild_profile.clear_guild_cache()
        self.addCleanup(chatter_guild_profile.clear_guild_cache)
        self.db = _GroupDB()

    def test_get_bot_traits(self):
        traits = chatter_group_state.get_bot_traits(
            self.db, GROUP, GUILD_BOT)
        self.assertIn(INFO, traits['backstory'])
        traits = chatter_group_state.get_bot_traits(self.db, GROUP, LONE_BOT)
        self.assertEqual(traits['backstory'], LONE_STORY)

    def test_get_other_group_bot(self):
        other = chatter_group_state.get_other_group_bot(
            self.db, GROUP, LONE_BOT)
        self.assertIn(INFO, other['backstory'])
        other = chatter_group_state.get_other_group_bot(
            self.db, GROUP, GUILD_BOT)
        self.assertEqual(other['backstory'], LONE_STORY)


class ConversationPromptTests(unittest.TestCase):
    """The finished prompt of each conversation with several speakers."""

    def setUp(self):
        chatter_guild_profile.clear_guild_cache()
        self.addCleanup(chatter_guild_profile.clear_guild_cache)
        self.guild_mates = _GroupDB(guilded=(GUILD_BOT, LONE_BOT))

    def _prompt(self, module, run):
        """The prompt the conversation would send to the model."""
        with patch.object(module, 'call_llm', return_value=None) as model, \
                patch.object(module, 'attach_speaker_gear'), \
                patch.object(module, '_maybe_talent_context',
                             return_value=None):
            run()
        model.assert_called_once()
        return str(model.call_args.args[1])

    def _quest(self, db, config=RP):
        run = handlers._quest_complete_conversation
        return self._prompt(handlers, lambda: run(
            db, None, config, 1, GROUP, 'Gruk', GUILD_BOT,
            ['Gruk', 'Mira'], 'Mark', 'A Quest', {},
        ))

    def _quest_objectives(self, db, config=RP):
        run = handlers._quest_objectives_conversation
        return self._prompt(handlers, lambda: run(
            db, None, config, 1, GROUP, 'Gruk', GUILD_BOT,
            ['Gruk', 'Mira'], 'Mark', 'A Quest', {},
        ))

    def _quest_accept(self, db, config=RP):
        run = handlers._quest_accept_conversation
        return self._prompt(handlers, lambda: run(
            db, None, config, 1, GROUP, 'Gruk', GUILD_BOT, ['Gruk', 'Mira'],
            'Mark', 'A Quest', 10, 'Elwynn', {},
        ))

    def _nearby(self, db, config=RP):
        run = handlers._nearby_object_conversation
        return self._prompt(handlers, lambda: run(
            db, None, config, 1, GROUP, GUILD_BOT, 'Gruk',
            ['Gruk', 'Mira'], [], 'Elwynn', '', False, False,
            config['LLMChatter.ChatterMode'], [],
        ))

    def _player_message(self, db, config=RP, brief_casual=False):
        addressed = {
            'guid': GUILD_BOT, 'name': 'Gruk', 'class': 'Warrior',
            'race': 'Human', 'level': 80, 'backstory': STORY,
            'travel_context': 'on foot',
        }
        run = handlers.execute_player_msg_conversation
        return self._prompt(handlers, lambda: run(
            db, None, config, 1, GROUP, addressed, [GRUK, MIRA],
            'Mark', 'hello', config['LLMChatter.ChatterMode'], [],
            ['Gruk', 'Mira'], brief_casual=brief_casual,
        ))

    def _idle(self, db, config=RP):
        run = chatter_group._idle_conversation
        return self._prompt(chatter_group, lambda: run(
            db, None, config, GROUP, [GRUK, MIRA],
            config['LLMChatter.ChatterMode'], [], ['Gruk', 'Mira'], 0,
        ))

    def _conversations(self):
        return (self._quest, self._quest_objectives, self._quest_accept,
                self._nearby, self._player_message, self._idle)

    def test_guild_mates_share_one_description(self):
        for conversation in self._conversations():
            with self.subTest(conversation.__name__):
                chatter_guild_profile.clear_guild_cache()
                prompt = conversation(self.guild_mates)
                self.assertEqual(prompt.count(INFO), 1)
                line = prompt.split(GUILD_LINE)[1].split('.')[0]
                self.assertEqual(sorted(line.split(', ')), ['Gruk', 'Mira'])

    def test_only_members_are_named(self):
        for conversation in self._conversations():
            with self.subTest(conversation.__name__):
                chatter_guild_profile.clear_guild_cache()
                prompt = conversation(_GroupDB())
                self.assertEqual(prompt.count(INFO), 1)
                self.assertIn(GUILD_LINE + 'Gruk.', prompt)

    def test_no_guild_description_outside_roleplay(self):
        normal = dict(RP, **{'LLMChatter.ChatterMode': 'normal'})
        for conversation in self._conversations():
            with self.subTest(conversation.__name__):
                chatter_guild_profile.clear_guild_cache()
                self.assertNotIn(INFO, conversation(self.guild_mates, normal))

    def test_no_guild_description_in_a_brief_casual_reply(self):
        prompt = self._player_message(self.guild_mates, brief_casual=True)
        self.assertNotIn(INFO, prompt)


class SingleSpeakerPromptTests(unittest.TestCase):
    """The finished prompt when one bot answers or speaks up."""

    def setUp(self):
        chatter_guild_profile.clear_guild_cache()
        self.addCleanup(chatter_guild_profile.clear_guild_cache)
        self.db = _GroupDB()

    def _prompt(self, run):
        with patch.object(chatter_group, 'call_llm',
                          return_value=None) as model, \
                patch.object(chatter_group, '_maybe_talent_context',
                             return_value=None):
            run()
        model.assert_called_once()
        return str(model.call_args.args[1])

    def test_reply_to_a_player(self):
        event = {'id': 1, 'subject_guid': LONE_BOT, 'extra_data': json.dumps({
            'player_name': 'Mark', 'player_message': 'hello', 'group_id': GROUP,
        })}
        with patch.object(chatter_group, 'find_addressed_bot',
                          return_value={'bot': 'Gruk'}):
            run = chatter_group.process_group_player_msg_event
            prompt = self._prompt(
                lambda: run(self.db, None, SINGLE_REPLY, event))
        self.assertIn(INFO, prompt)
        self.assertIn(STORY, prompt)

    def test_idle_line(self):
        prompt = self._prompt(lambda: chatter_group._idle_single_statement(
            self.db, None, RP, GROUP, [GRUK], 'roleplay', [],
            ['Gruk', 'Mark'], 0,
        ))
        self.assertIn(INFO, prompt)
        self.assertIn(STORY, prompt)

    def test_no_guild_description_outside_roleplay(self):
        normal = dict(RP, **{'LLMChatter.ChatterMode': 'normal'})
        prompt = self._prompt(lambda: chatter_group._idle_single_statement(
            self.db, None, normal, GROUP, [GRUK], 'normal', [],
            ['Gruk', 'Mark'], 0,
        ))
        self.assertNotIn(INFO, prompt)

    def _sent_prompt(self, module, run):
        """The prompt handed to the shared single-speaker sender."""
        with patch.object(module, 'run_single_reaction',
                          return_value={'ok': False}) as send, \
                patch.object(module, '_maybe_talent_context',
                             return_value=None), \
                patch.object(module, 'build_gear_context', return_value=''):
            run()
        send.assert_called_once()
        return send.call_args.kwargs['prompt']

    def _event(self):
        return {'id': 1, 'extra_data': json.dumps({
            'bot_guid': GUILD_BOT, 'bot_name': 'Gruk', 'group_id': GROUP,
            'bot_class': 1, 'bot_race': 1, 'bot_level': 80,
            'zone_id': 12, 'zone_name': 'Elwynn Forest',
        }), 'map_id': 1}

    def test_event_reaction(self):
        prompt = self._sent_prompt(
            chatter_handler_pipeline,
            lambda: chatter_handler_pipeline.run_group_handler(
                self.db, None, RP, self._event(),
                event_type_label='bot_group_kill',
                extract_fields=lambda ed: {},
                build_prompt=lambda ctx: 'PROMPT',
                inject_mood=False,
            ))
        self.assertIn(INFO, prompt)
        self.assertIn(STORY, prompt)

    def test_zone_transition(self):
        prompt = self._sent_prompt(
            handlers,
            lambda: handlers.process_group_zone_transition_event(
                self.db, None, RP, self._event()))
        self.assertIn(INFO, prompt)
        self.assertIn(STORY, prompt)

    def test_second_bot_reply(self):
        prompt = self._prompt(lambda: chatter_group._try_second_bot_response(
            self.db, None, RP, GROUP, LONE_BOT, 'Mark', 'hello', 'roleplay', 1,
            antecedent=SimpleNamespace(speaker='Mira', text='hi'),
        ))
        self.assertIn(INFO, prompt)
        self.assertIn(STORY, prompt)


if __name__ == '__main__':
    unittest.main()
