use strict;
use warnings;
use Test::More tests => 2;
use Fixture::Polyglot;

like($ENV{TEST_TIER} // '', qr/^(?:fast|full)$/, 'TEST_TIER is set');
is(Fixture::Polyglot::add(2, 3), 5, 'add');
Fixture::Polyglot::mark_ran('fast-ran');
