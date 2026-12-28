import json
from unittest.mock import Mock, patch

import httpx
from django.test import SimpleTestCase

from src.core.cms.adp.middleware.permission_request_cache import PermissionRequestCacheMiddleware
from src.core.integrations.module_contracts import ADP_PERMISSION_CHECK, MENU_CAN_SEE_ITEM
from src.core.integrations.exceptions import DuplicateProvider
from src.core.integrations.transports import http, local, redis_bus


class RedisDeliveryTests(SimpleTestCase):
    def test_votes_stay_local_and_notifications_have_one_channel(self):
        bus = redis_bus.RedisEventBus()
        with patch.object(bus, '_ensure_listener'), patch.object(redis_bus, '_redis_client') as client:
            for event in (MENU_CAN_SEE_ITEM, ADP_PERMISSION_CHECK):
                bus.subscribe(event, lambda: False)
                self.assertEqual(bus.emit(event, {}), [False])
            client.assert_not_called()
            bus.emit('demo.changed', {'value': 1})
            publish = client.return_value.publish
            publish.assert_called_once()
            self.assertEqual(publish.call_args.args[0], 'ergo:bridge:events:demo.changed')

    def test_legacy_double_publish_and_unhandled_events(self):
        bus = redis_bus.RedisEventBus()
        handler = Mock()
        with patch.object(bus, '_ensure_listener'):
            bus.subscribe('demo.changed', handler)
            bus.subscribe(MENU_CAN_SEE_ITEM, handler)

        def message(event, channel):
            return dict(type='pmessage', channel='ergo:bridge:events:' + channel,
                        data=json.dumps(dict(event=event, payload={'value': 1})))

        with (
            patch.object(redis_bus, '_redis_client') as client,
            patch.object(redis_bus, 'prepare_incoming_kwargs', side_effect=lambda x: x) as prepare,
        ):
            client.return_value.pubsub.return_value.listen.return_value = [
                message('demo.changed', 'demo.changed'), message('demo.changed', '*'),
                message('demo.other', 'demo.other'), message(MENU_CAN_SEE_ITEM, MENU_CAN_SEE_ITEM),
            ]
            bus._listen_loop()
            prepare.assert_called_once()
            handler.assert_called_once_with(value=1)


class GroupReadTests(SimpleTestCase):
    def setUp(self):
        self.transport = http.HttpTransport()
        self.bases = ['http://one', 'http://two']
        self.enterContext(patch.object(http, '_remote_bases_for_group', return_value=self.bases))

    def test_one_fetch_per_peer_per_request_and_independent_results(self):
        def read(base, group):
            return {'shared': [base], base: group}

        def request(_):
            first = self.transport.all('demo')
            first['shared'].clear()
            self.transport.provide_many('demo', 'local', 1)
            second = self.transport.all('demo')
            self.transport.unregister_many('demo', 'local')
            self.assertEqual(second['shared'], ['http://one'])
            self.assertEqual(second['local'], 1)
            self.assertEqual(second['http://two'], 'demo')

        with patch.object(self.transport, '_remote_all', side_effect=read) as remote:
            for _ in range(2):
                PermissionRequestCacheMiddleware(request)(None)
            self.assertEqual(remote.call_count, 4)
            self.transport.all('demo')
            self.transport.all('demo')
            self.assertEqual(remote.call_count, 8)

    def test_failed_peer_retried_without_requerying_successful_peers(self):
        seen = set()

        def read(base, group):
            if base.endswith('two') and base not in seen:
                seen.add(base)
                raise httpx.ReadTimeout('temporary')
            return {base: group}

        def request(_):
            self.assertEqual(self.transport.all('demo'), {'http://one': 'demo'})
            self.assertEqual(len(self.transport.all('demo')), 2)

        with patch.object(self.transport, '_remote_all', side_effect=read) as remote:
            with self.assertLogs(http.logger, level='ERROR'):
                PermissionRequestCacheMiddleware(request)(None)
            self.assertEqual(remote.call_count, 3)

    def test_429_suppressed_only_for_this_peer_group_and_request(self):
        self.bases.pop()
        req = httpx.Request('GET', 'http://one/internal/bridge/all')
        error = httpx.HTTPStatusError('limit', request=req, response=httpx.Response(429, request=req))

        def request(_):
            self.assertEqual(self.transport.all('demo'), {})
            self.assertEqual(self.transport.all('demo'), {})
            self.assertEqual(self.transport.all('other'), {'second': True})

        with patch.object(self.transport, '_remote_all', side_effect=[
            error, {'second': True}, {'recovered': True},
        ]):
            with self.assertLogs(http.logger, level='WARNING'):
                PermissionRequestCacheMiddleware(request)(None)
            self.assertEqual(PermissionRequestCacheMiddleware(
                lambda _: self.transport.all('demo'))(None), {'recovered': True})


class TransportContractTests(SimpleTestCase):
    def test_registration_conflicts_and_snapshots(self):
        for transport in (local.LocalTransport(), http.HttpTransport()):
            with self.subTest(transport=type(transport).__name__):
                first, second = Mock(), Mock()
                transport.provide('demo', first)
                transport.provide('demo', first)
                with self.assertRaises(DuplicateProvider):
                    transport.provide('demo', second)
                self.assertTrue(transport.has('demo'))
                snapshot = transport.local_providers()
                transport.provide('demo', second, override=True)
                self.assertIs(snapshot['demo'], first)
                self.assertIs(transport.local_providers()['demo'], second)
                transport.provide_many('menu', 'item', 1)
                group = transport.local_group('menu')
                transport.unregister_many('menu', 'item')
                self.assertEqual(group, {'item': 1})
                self.assertEqual(transport.local_group('menu'), {})
                transport.reset()
                self.assertEqual(transport.local_providers(), {})

    @patch.object(redis_bus.RedisEventBus, '_ensure_listener')
    def test_subscriptions_change_only_for_next_event(self, listener):
        for bus in (local.LocalEventBus(), redis_bus.RedisEventBus()):
            with self.subTest(bus=type(bus).__name__):
                last = Mock(return_value=False)

                def first():
                    bus.unsubscribe(MENU_CAN_SEE_ITEM, last)
                    return True

                bus.subscribe(MENU_CAN_SEE_ITEM, first)
                bus.subscribe(MENU_CAN_SEE_ITEM, first)
                bus.subscribe(MENU_CAN_SEE_ITEM, last)
                self.assertEqual(bus.emit(MENU_CAN_SEE_ITEM, {}), [True, False])
                self.assertEqual(bus.emit(MENU_CAN_SEE_ITEM, {}), [True])
                last.assert_called_once_with()
        self.assertEqual(listener.call_count, 2)
