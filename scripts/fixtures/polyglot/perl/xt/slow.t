use strict;
use warnings;
use Test::More tests => 2;
use Fixture::Polyglot;

isnt($ENV{TEST_TIER} // '', 'fast', 'a slow test never runs in the fast tier');
ok($ENV{EXTENDED_TESTING}, 'the full tier sets EXTENDED_TESTING');
Fixture::Polyglot::mark_ran('slow-ran');
